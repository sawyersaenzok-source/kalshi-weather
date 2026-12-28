"""Offline tests for kalshi_weather.history, using invented responses in the API's format."""

import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from kalshi_weather import history as h

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeClient:
    """Serves fixtures by path instead of calling the API."""

    def __init__(self):
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(path)
        if path == "/historical/cutoff":
            return {"market_settled_ts": "2026-10-18T00:00:00Z"}
        if path.startswith("/series/") and path.endswith("/candlesticks"):
            return load("live_candles")
        if path.startswith("/historical/markets/"):
            return load("historical_candles")
        raise AssertionError(f"unexpected path {path}")

    def paginate(self, path, params, key="markets"):
        name = {"/markets": "live_markets", "/historical/markets": "historical_markets"}[path]
        yield from load(name)[key]


def test_market_date():
    assert h.market_date("KXHIGHNY-26DEC16") == date(2026, 12, 16)
    assert h.market_date("garbage") is None


def test_settlement_source_and_station_from_rules():
    m = load("live_markets")["markets"][0]
    assert h.settlement_source(m["rules_primary"]) == "The Weather Company"
    assert h.station(m["rules_primary"]) == "New York City (CLINYC)"
    nws = ("If the highest temperature recorded in Central Park, New York for Jan 5, 2026 "
           "as reported by the National Weather Service's Climatological Report (Daily), "
           "is between 40-41°, then the market resolves to Yes.")
    assert h.settlement_source(nws) == "the National Weather Service's Climatological Report (Daily)"
    assert h.settlement_source("no source named here") == ""
    assert h.station(nws) == "Central Park, New York"


@pytest.mark.parametrize("st,lo,hi,sub,expected", [
    ("between", 57, 58, "57° to 58°", (57, 58)),
    ("greater", 64, None, "65° or above", (65, None)),
    ("less", None, 57, "56° or below", (None, 56)),
])
def test_yes_range(st, lo, hi, sub, expected):
    m = {"ticker": "X", "strike_type": st, "floor_strike": lo, "cap_strike": hi, "yes_sub_title": sub}
    assert h.yes_range(m) == expected


def test_yes_range_flags_title_mismatch(caplog):
    m = {"ticker": "X", "strike_type": "greater", "floor_strike": 64, "yes_sub_title": "64° or above"}
    h.yes_range(m)
    assert "disagrees" in caplog.text


def test_every_fixture_bracket_matches_its_title(caplog):
    for name in ("live_markets", "historical_markets"):
        for m in load(name)["markets"]:
            h.yes_range(m)
    assert "disagrees" not in caplog.text


def test_settled_result_matches_recorded_high():
    """The YES bracket is the one containing expiration_value (Kalshi's ground truth)."""
    for m in load("live_markets")["markets"]:
        lo, hi = h.yes_range(m)
        high = float(m["expiration_value"])
        inside = (lo is None or high >= lo) and (hi is None or high <= hi)
        assert (m["result"] == "yes") == inside, m["ticker"]


def test_candle_row_live_and_historical_shapes_map_to_same_columns():
    live = h.candle_row("T", "E", load("live_candles")["candlesticks"][-1])
    hist = h.candle_row("T", "E", load("historical_candles")["candlesticks"][-1])
    assert set(live) == set(hist) == set(h.CANDLE_COLUMNS)
    assert live["yes_ask_close"] != "" and hist["yes_ask_close"] != ""
    assert live["volume"] != "" and hist["open_interest"] != ""


def test_source_changes():
    rows = [
        {"market_date": "2026-01-01", "settlement_source": "NWS", "station": "A"},
        {"market_date": "2026-01-02", "settlement_source": "NWS", "station": "A"},
        {"market_date": "2026-01-03", "settlement_source": "TWC", "station": "A"},
    ]
    ch = h.source_changes(rows)
    assert [c["date"] for c in ch] == ["2026-01-03"]


def test_run_end_to_end(tmp_path, monkeypatch):
    fixed_now = datetime(2026, 12, 17, 22, 0, tzinfo=timezone.utc)

    class FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now

    monkeypatch.setattr(h, "datetime", FixedDT)
    client = FakeClient()
    res = h.run(days=90, out_dir=tmp_path, client=client)

    n_live = len(load("live_markets")["markets"])
    n_hist = len(load("historical_markets")["markets"])
    assert res["n_markets"] == n_live + n_hist
    rows = list(csv.DictReader(res["markets_csv"].open(encoding="utf-8")))
    assert {r["endpoint"] for r in rows} == {"live", "historical"}
    assert all(r["rules_primary"] and r["settlement_source"] for r in rows)
    candles = list(csv.DictReader(res["candles_csv"].open(encoding="utf-8")))
    assert len(candles) == 3 * res["n_markets"]
    # historical markets use the historical candle endpoint
    assert any(p.startswith("/historical/markets/") for p in client.calls)
    assert not any("order" in p for p in client.calls)
