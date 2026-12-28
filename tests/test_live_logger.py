"""Offline tests for kalshi_weather.live_logger, using invented responses in the API's format."""

import csv
import gzip
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kalshi_weather import live_logger as ll

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeKalshi:
    def __init__(self, fail_series=()):
        self.fail_series = set(fail_series)
        self.paths = []

    def paginate(self, path, params, key="markets"):
        assert path == "/markets" and params["status"] == "open"
        if params["series_ticker"] in self.fail_series:
            raise RuntimeError("HTTP 503")
        if params["series_ticker"] == "KXHIGHDEN":
            yield from load("live_open_markets_den")["markets"]

    def get(self, path, params=None):
        self.paths.append(path)
        assert path == "/markets/orderbooks", "only the order book endpoint may be called"
        wanted = {v for k, v in params if k == "tickers"}
        return {"orderbooks": [b for b in load("live_orderbooks_den")["orderbooks"]
                               if b["ticker"] in wanted]}


class FakeIEM:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def mos_csv(self, model, sts, ets, retries=6, station="KNYC", timeout=180, delay=30.0):
        self.calls.append(station)
        self.kwargs = {"retries": retries, "timeout": timeout, "delay": delay}
        if self.fail:
            raise RuntimeError("HTTP 429")
        return (FIX / "iem_mos_nbs_20260115.csv").read_text(encoding="utf-8")


def read_snapshot(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def read_runs(out):
    with (out / "runs.csv").open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_icao_from_rules():
    m = load("live_open_markets_den")["markets"][0]
    assert ll.icao_from_rules(m["rules_primary"]) == "KDEN"
    assert ll.icao_from_rules("If the maximum temperature recorded at Chicago (CLIMDW) for "
                              "Dec 19, 2026, is greater than 45° ...") == "KMDW"
    assert ll.icao_from_rules("If the highest temperature recorded in Central Park, New York "
                              "for Jan 5 ...") is None


def test_snapshot_has_full_books_markets_and_forecast(tmp_path):
    iem = FakeIEM()
    res = ll.run(tmp_path, kalshi=FakeKalshi(), iem=iem, series={"KXHIGHDEN": "KDEN"})
    snap = read_snapshot(res["path"])

    den = snap["series"]["KXHIGHDEN"]
    assert len(den["markets"]) == 3
    raw = {b["ticker"]: b["orderbook_fp"] for b in load("live_orderbooks_den")["orderbooks"]}
    assert set(den["orderbooks"]) == set(raw)
    for t, book in den["orderbooks"].items():
        assert book["orderbook_fp"] == raw[t]          # every level kept, unchanged
        assert book["fetched_at_utc"].endswith("Z")
    assert all(s["icao"] == "KDEN" for s in den["stations"].values())
    assert den["stations"]["KXHIGHDEN-26DEC19-T51"]["settlement_source"] == "The Weather Company"

    fc = snap["forecasts"]["KDEN"]
    assert fc["status"] == "fetched" and iem.calls == ["KDEN"]
    assert len({r["runtime"] for r in fc["rows"]}) == 1    # only the latest run
    assert fc["runtime_utc"] == max(r["runtime"] for r in fc["rows"]).replace(" ", "T") + "Z"
    assert snap["errors"] == [] and snap["read_only"] is True

    (row,) = read_runs(tmp_path)
    assert row["markets"] == "3" and row["orderbooks"] == "3" and row["errors"] == ""


def test_forecast_cached_between_refreshes(tmp_path):
    iem = FakeIEM()
    ll.run(tmp_path, kalshi=FakeKalshi(), iem=iem, series={"KXHIGHDEN": "KDEN"})
    res = ll.run(tmp_path, kalshi=FakeKalshi(), iem=iem, series={"KXHIGHDEN": "KDEN"})
    assert iem.calls == ["KDEN"]
    assert res["snapshot"]["forecasts"]["KDEN"]["status"] == "cached"
    assert len(read_runs(tmp_path)) == 2

    res = ll.run(tmp_path, kalshi=FakeKalshi(), iem=iem, series={"KXHIGHDEN": "KDEN"},
                 forecast_every=timedelta(0))
    assert iem.calls == ["KDEN", "KDEN"]
    assert res["snapshot"]["forecasts"]["KDEN"]["status"] == "fetched"


def test_failures_are_recorded_and_run_continues(tmp_path):
    ll.run(tmp_path, kalshi=FakeKalshi(), iem=FakeIEM(), series={"KXHIGHDEN": "KDEN"},
           forecast_every=timedelta(0))
    res = ll.run(tmp_path, kalshi=FakeKalshi(fail_series={"KXHIGHNY"}), iem=FakeIEM(fail=True),
                 series={"KXHIGHNY": "KNYC", "KXHIGHDEN": "KDEN"}, forecast_every=timedelta(0))
    snap = res["snapshot"]
    assert "KXHIGHDEN" in snap["series"] and "KXHIGHNY" not in snap["series"]
    assert snap["forecasts"]["KDEN"]["status"] == "cached_after_error"
    assert snap["forecasts"]["KNYC"]["status"] == "error"
    assert any(e.startswith("KXHIGHNY:") for e in snap["errors"])
    assert read_runs(tmp_path)[-1]["series_ok"] == "1"


def test_missing_orderbook_is_an_error(tmp_path):
    class Short(FakeKalshi):
        def get(self, path, params=None):
            data = super().get(path, params)
            data["orderbooks"] = data["orderbooks"][:-1]
            return data

    res = ll.run(tmp_path, kalshi=Short(), iem=FakeIEM(), series={"KXHIGHDEN": "KDEN"})
    assert "KXHIGHDEN" not in res["snapshot"]["series"]
    assert "no order book returned" in res["snapshot"]["errors"][0]


def test_books_are_on_disk_before_iem_is_asked(tmp_path):
    seen = {}

    class Peek(FakeIEM):
        def mos_csv(self, *a, **k):
            (path,) = tmp_path.glob("*/*.json.gz")
            snap = read_snapshot(path)
            seen["books"] = len(snap["series"]["KXHIGHDEN"]["orderbooks"])
            seen["forecasts"] = snap["forecasts"]
            return super().mos_csv(*a, **k)

    iem = Peek()
    res = ll.run(tmp_path, kalshi=FakeKalshi(), iem=iem, series={"KXHIGHDEN": "KDEN"})
    assert seen == {"books": 3, "forecasts": {}}
    assert iem.kwargs == {"retries": ll.IEM_RETRIES, "timeout": ll.IEM_TIMEOUT, "delay": ll.IEM_RETRY_DELAY}
    final = read_snapshot(res["path"])
    assert final["forecasts"]["KDEN"]["status"] == "fetched"      # rewritten with the forecast
    assert not list(tmp_path.glob("*/*.tmp"))


def test_iem_not_asked_past_the_budget(tmp_path):
    ll.run(tmp_path, kalshi=FakeKalshi(), iem=FakeIEM(), series={"KXHIGHDEN": "KDEN"})
    iem = FakeIEM()
    res = ll.run(tmp_path, kalshi=FakeKalshi(), iem=iem, series={"KXHIGHDEN": "KDEN"},
                 forecast_every=timedelta(0), forecast_budget=timedelta(0))
    fc = res["snapshot"]["forecasts"]["KDEN"]
    assert iem.calls == [] and fc["status"] == "cached_after_error" and "budget" in fc["error"]
    assert len(res["snapshot"]["series"]["KXHIGHDEN"]["orderbooks"]) == 3
    assert "budget" in read_runs(tmp_path)[-1]["errors"]
