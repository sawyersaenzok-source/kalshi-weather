"""Offline tests for the AAA gas modules (gas_history, eia, gas_calibration, gas_wholesale)."""

import json
import math
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from kalshi_weather import eia, gas_calibration as gc, gas_history as gh, gas_wholesale as gw

FIX = Path(__file__).parent / "fixtures"

RULES = ("If average regular gas prices for United States are strictly greater than $4.2450 "
         "on Oct 31, 2026 according to AAA, then the market resolves to Yes.")


def market(thr="4.245", result="no", value="4.1837", ev="KXAAAGASD-26OCT31", **kw):
    m = {"ticker": f"{ev}-{thr}", "event_ticker": ev, "strike_type": "greater",
         "floor_strike": float(thr), "cap_strike": None, "yes_sub_title": f"Above {thr}",
         "result": result, "expiration_value": value, "open_time": "2026-10-30T12:00:00Z",
         "close_time": "2026-10-31T03:59:00Z", "settlement_ts": "2026-10-31T11:14:58Z",
         "rules_primary": RULES.replace("4.2450", thr), "rules_secondary": ""}
    m.update(kw)
    return m


# ------------------------------------------------------------- gas_history

def test_region_source_threshold_from_rules():
    m = market()
    assert gh.region(m["rules_primary"]) == "United States"
    assert gh.region("If average regular gas prices for the United States are strictly greater") == "United States"
    assert gh.region("If average regular gas prices for \nUnited States are strictly greater") == "United States"
    assert gh.settlement_source(m["rules_primary"]) == "AAA"
    assert str(gh.threshold(m)) == "4.245"


def test_date_and_source_from_rules_variants():
    r = ("If average regular gas prices for United States are strictly greater than $3.470 "
         "on Mar 16, 2026 according to AAA,  the market resolves to Yes.")
    assert gh.gas_date(r, "KXAAAGASW-26MAR16TH") == "2026-03-16"
    assert gh.gas_date("no date", "KXAAAGASD-26OCT31") == "2026-10-31"
    assert gh.gas_source(r) == "AAA"


def test_threshold_rejects_non_greater_and_flags_subtitle(caplog):
    assert gh.threshold(market(strike_type="between")) is None
    assert gh.threshold(market(rules_primary="If gas is between $4 and $5 ...")) is None
    with caplog.at_level("WARNING"):
        gh.threshold(market(yes_sub_title="Above 4.30"))
    assert "disagrees" in caplog.text


def test_gas_market_row():
    r = gh.gas_market_row(market(), "live")
    assert r["series"] == "KXAAAGASD"
    assert r["market_date"] == "2026-10-31"
    assert r["threshold"] == "4.245"
    assert r["region"] == "United States" and r["settlement_source"] == "AAA"
    assert r["cap_strike"] == "" and r["endpoint"] == "live"
    assert set(r) == set(gh.GAS_MARKET_COLUMNS)


def rows_for(ladder, value, ev="KXAAAGASD-26OCT31"):
    """Settled rows for a ladder; 'strictly greater' decides each result."""
    return [gh.gas_market_row(market(t, "yes" if float(value) > float(t) else "no", value, ev), "live")
            for t in ladder]


def test_aaa_daily_value_and_bounds():
    rows = rows_for(["4.17", "4.18", "4.185", "4.19"], "4.1837")
    rows += rows_for(["4.10", "4.20"], "4.1837", ev="KXAAAGASM-26OCT31")
    (d,) = gh.aaa_daily(rows)
    assert d["date"] == "2026-10-31" and d["aaa_value"] == "4.1837"
    assert d["value_series"] == "KXAAAGASD+KXAAAGASM"
    assert d["yes_lower_bound"] == "4.18" and d["no_upper_bound"] == "4.185"
    assert d["consistent"] is True and d["n_distinct_values"] == 1


def test_aaa_daily_value_equal_to_threshold_is_no():
    rows = rows_for(["4.18", "4.185"], "4.185")   # 4.185 is not strictly greater than 4.185
    (d,) = gh.aaa_daily(rows)
    assert d["no_upper_bound"] == "4.185" and d["consistent"] is True


def test_aaa_daily_flags_contradiction_and_missing_value():
    rows = rows_for(["4.18", "4.19"], "4.1837")
    rows[1]["result"] = "yes"                       # contradicts 4.1837
    (d,) = gh.aaa_daily(rows)
    assert d["consistent"] is False
    rows = rows_for(["4.18", "4.19"], "4.1837")
    for r in rows:
        r["expiration_value"] = ""
    (d,) = gh.aaa_daily(rows)
    assert d["aaa_value"] == "" and d["consistent"] == "" and d["yes_lower_bound"] == "4.18"


# ---------------------------------------------------------------------- eia

class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, pages):
        self.pages, self.params, self.headers = list(pages), [], {}

    def get(self, url, params=None, timeout=None):
        self.params.append(dict(params))
        return self.pages.pop(0)


def test_eia_fetch_paginates_and_converts(monkeypatch):
    page = json.loads((FIX / "eia_spot_page.json").read_text())
    first = {"response": {"total": "3", "data": page["response"]["data"][:2]}}
    second = {"response": {"total": "3", "data": page["response"]["data"][2:]}}
    s = FakeSession([FakeResp({}, 429), FakeResp(first), FakeResp(second)])
    monkeypatch.setattr(eia.time, "sleep", lambda *_: None)
    data = eia.fetch_series("RWTC", "2026-12-01", session=s, key="TESTKEY")
    assert [d["period"] for d in data] == ["2026-12-11", "2026-12-14", "2026-12-15"]
    assert s.params[-1]["offset"] == 2 and s.params[0]["facets[series][]"] == "RWTC"
    assert "kalshi-weather" in s.headers["User-Agent"]
    rows = eia.to_rows("RWTC", data)
    assert rows[0]["name"] == "wti" and rows[0]["units"] == "$/BBL"


def test_eia_load_wide_converts_barrels(tmp_path):
    import csv
    p = tmp_path / "e.csv"
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=eia.COLUMNS)
        w.writeheader()
        w.writerow({"date": "2026-12-15", "series_id": "RWTC", "name": "wti", "value": "84",
                    "units": "$/BBL", "description": ""})
        w.writerow({"date": "2026-12-15", "series_id": "X", "name": "nyh_conv_gas", "value": "2.12",
                    "units": "$/GAL", "description": ""})
    wide = eia.load_wide(p)
    assert wide["wti"]["2026-12-15"] == pytest.approx(2.0)
    assert wide["nyh_conv_gas"]["2026-12-15"] == pytest.approx(2.12)


# ---------------------------------------------------------- gas_calibration

def test_calibration_snapshots_respect_trading_window():
    m = gh.gas_market_row(market("4.18", "yes"), "live")
    # D-1 = 2026-10-30 (EDT). 10:00 ET = 14:00Z, 16:00 ET = 20:00Z, 22:00 ET = 02:00Z on the 31st.
    ts = lambda h: int(datetime(2026, 10, 30, h, tzinfo=timezone.utc).timestamp())
    asks = {m["ticker"]: [(ts(14), "0.9500"), (ts(20), "1.0000")]}
    out = list(gc.take_snapshots([m], asks, {}))
    st = {r["snapshot"]: s for r, s in out}
    assert st == {"D-1 10:00 ET": "ok", "D-1 16:00 ET": "no ask", "D-1 22:00 ET": "no candle"}


def test_calibration_table_gap_and_buckets():
    snaps = []
    for i, (ask, res) in enumerate([("0.05", "no"), ("0.05", "no"), ("0.95", "yes"), ("0.95", "no")]):
        snaps.append({"series": "KXAAAGASD", "snapshot": "D-1 10:00 ET", "market_date": f"2026-10-{10+i}",
                      "yes_ask": ask, "result": res})
    t = gc.calibration_table(snaps, boot=200)
    low = next(r for r in t if r["bucket"] == "0-10c" and r["snapshot"] == "D-1 10:00 ET")
    high = next(r for r in t if r["bucket"] == "90-100c" and r["snapshot"] == "D-1 10:00 ET")
    assert low["n"] == 2 and low["win_rate"] == 0 and low["gap"] == pytest.approx(-0.05)
    assert high["win_rate"] == 0.5 and high["gap"] == pytest.approx(-0.45)
    assert any(r["snapshot"] == gc.ALL for r in t)


def test_quote_table_uses_two_sided_quotes_and_flags_tight():
    base = {"series": "KXAAAGASD", "snapshot": "D-1 10:00 ET", "market_date": "2026-10-10"}
    snaps = [dict(base, yes_bid="0.4800", yes_ask="0.5300", result="yes"),   # exactly 5c: tight
             dict(base, yes_bid="0.2000", yes_ask="0.9000", result="no"),    # wide, mid 55c
             dict(base, yes_bid="0.0000", yes_ask="0.6000", result="no")]    # no bid: excluded
    t = {r["group"]: r for r in gc.quote_table(snaps, boot=50) if r["dates_used"] == "all"}
    assert t["mid 50-70c"]["n"] == 2
    assert t["mid 50-70c"]["win_minus_bid"] == pytest.approx(0.5 - 0.34)
    assert t[gc.TIGHT]["n"] == 1


# ------------------------------------------------------------ gas_wholesale

def test_window_and_lag_use_only_prior_days():
    w = gw.AsOf({"2026-12-11": 2.00, "2026-12-14": 2.10, "2026-12-15": 2.30})  # Fri, Mon, Tue
    d = date(2026, 12, 15)
    assert gw.window(w, d, 1) == pytest.approx(0.10)    # W(Mon) - W(Sun=Fri)
    assert gw.lag(w, d, 0) == pytest.approx(0.20)       # same day, reference only
    assert gw.lag(w, date(2026, 12, 14), 1) == 0        # Sun - Sat: both Friday's close
    assert gw.window(w, d, 3) == pytest.approx(0.10)    # W(Mon) - W(Fri)
    assert gw.window(w, d, 4) is None                   # Thu 10th is before the data starts
    assert w(date(2026, 12, 10)) is None
    assert w(date(2026, 12, 16)) is None                # after the last posted day: unknown, not flat


def test_corr_and_ols():
    xs = [1, 2, 3, 4, 5]
    ys = [2 * x + 1 for x in xs]
    assert gw.corr(xs, ys) == pytest.approx(1.0)
    coef, r2 = gw.ols([[x] for x in xs], ys)
    assert coef == pytest.approx([1.0, 2.0]) and r2 == pytest.approx(1.0)
    assert math.isnan(gw.corr([1, 1, 1], [1, 2, 3]))


def test_daily_changes_need_consecutive_days():
    aaa = {date(2026, 1, 1): 3.0, date(2026, 1, 2): 3.01, date(2026, 1, 4): 3.05}
    assert gw.daily_changes(aaa) == {date(2026, 1, 2): pytest.approx(0.01)}
