"""Offline tests for the gas model, EIA release timing and the locked forward test."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from kalshi_weather import gas_leads as gl, gas_model as gm
from kalshi_weather.eia import published_through
from kalshi_weather.gas_wholesale import AsOf, daily_changes

ET = ZoneInfo("America/New_York")


def et(*a):
    return datetime(*a, tzinfo=ET).astimezone(timezone.utc)


@pytest.mark.parametrize("at,through", [
    (et(2026, 7, 14, 22), date(2026, 7, 6)),     # captured 07-14: page ran through 07-06
    (et(2026, 7, 15, 10), date(2026, 7, 6)),     # release day, before the release
    (et(2026, 7, 15, 16), date(2026, 7, 13)),
    (et(2026, 5, 27, 22), date(2026, 5, 18)),    # Memorial Day week: moved to Thursday
    (et(2026, 5, 28, 16), date(2026, 5, 26)),
    (et(2026, 8, 13, 20), date(2026, 8, 11)),    # one-day lag from 08-12
    (et(2026, 10, 19, 12), date(2026, 10, 14)),
    (et(2026, 12, 18, 17), date(2026, 12, 15)),  # matches the API on that day
])
def test_published_through_matches_archived_pages(at, through):
    assert published_through(at) == through


def daily(start, n, f):
    return {start + timedelta(days=i): f(i) for i in range(n)}


def test_features_ignore_unpublished_prices_and_future_aaa():
    s = date(2026, 6, 1)
    w = {d.isoformat(): 3 + 0.01 * i for i, d in enumerate(daily(s, 60, float))}
    d, at = date(2026, 7, 14), et(2026, 7, 13, 22)                # newest published: 07-06
    aaa = daily(s, 60, lambda i: 4 + 0.001 * i * i)
    f = gm.features(d, at, daily_changes(aaa), [AsOf(w)])
    assert f["through"] == date(2026, 7, 6)
    assert f["w1"] == pytest.approx(0.0) and f["w2"] == pytest.approx(0.07)
    w2 = {k: (99.0 if k > "2026-07-06" else v) for k, v in w.items()}
    aaa2 = {k: (99.0 if k >= d else v) for k, v in aaa.items()}
    assert gm.features(d, at, daily_changes(aaa2), [AsOf(w2)]) == f


def test_walk_forward_learns_momentum_without_look_ahead():
    s = date(2026, 4, 1)
    aaa, x, v = {}, 0.01, 4.0
    for i in range(60):
        aaa[s + timedelta(days=i)] = v
        x *= -0.9
        v += x
    dA = daily_changes(aaa)
    feats = {d: {"da1": dA[d - timedelta(days=1)]} for d in dA if d - timedelta(days=1) in dA}
    p = gm.walk_forward(aaa, feats, ("da1",))
    last = max(p)
    assert p[last][0] == pytest.approx(aaa[last])
    changed = dict(aaa)
    changed[last] += 1  # the day being forecast must not affect its own forecast
    assert gm.walk_forward(changed, feats, ("da1",))[last] == p[last]


def test_prob_above_is_monotone_and_centred():
    errs = [-0.02, -0.01, 0.0, 0.01, 0.02]
    ps = [gm.prob_above(x, 4.0, errs) for x in (3.9, 3.99, 4.0, 4.01, 4.1)]
    assert ps == sorted(ps, reverse=True)
    assert ps[2] == pytest.approx(0.5) and ps[0] > 0.99 and ps[-1] < 0.01


def row(p, bid, ask, y, d="2026-07-01", main=True):
    return {"market_date": d, "snapshot": "D-1 10:00 ET", "model": gm.PRIMARY, "ticker": "T", "p": p,
            "bid": bid, "ask": ask, "mid": (bid + ask) / 2, "y": y, "main": main}


def test_compare_gate_and_backtest():
    rows = [row(0.9, 0.5, 0.6, 1), row(0.1, 0.5, 0.6, 0), row(0.0, 0.1, 0.9, 1, main=False)]
    c = gm.compare(rows, gm.PRIMARY)
    assert c["contracts"] == 2 and c["brier_model"] == pytest.approx(0.01)
    assert gm.gate_passes(c)
    assert not gm.gate_passes({"brier_diff": -1, "logloss_diff": 0.1})
    t = gm.backtest(rows[:2])
    assert [x["side"] for x in t] == ["YES", "NO"]
    assert Decimal(t[0]["pnl"]) == Decimal("0.4") - Decimal("0.0168")


def lead_market(d, bid, ask, result, series="KXAAAGASD"):
    md = date.fromisoformat(d)
    at = datetime(md.year, md.month, md.day, 3, tzinfo=timezone.utc)      # 22:00 EST on D-1
    m = {"series": series, "ticker": f"{series}-{d}", "market_date": d, "threshold": "3.4", "result": result,
         "open_time": (at - timedelta(hours=14)).isoformat(), "close_time": (at + timedelta(hours=2)).isoformat()}
    t = int(at.timestamp())
    return m, {m["ticker"]: [(t, ask)]}, {m["ticker"]: [(t, bid)]}


def lead_trades(*specs):
    ms, asks, bids = [], {}, {}
    for s in specs:
        m, a, b = lead_market(*s)
        ms.append(m)
        asks.update(a)
        bids.update(b)
    return gl.trades_for(gl.LEADS["daily_2200"], ms, asks, bids)


def test_leads_only_count_new_markets_and_locked_quotes():
    t = lead_trades(("2026-12-18", "0.15", "0.20", "no"),     # settled on the lock day: excluded
                    ("2026-12-19", "0.15", "0.20", "no"),
                    ("2026-12-20", "0.28", "0.32", "no"),     # midpoint exactly 30c: excluded
                    ("2026-12-21", "0.00", "0.25", "no"),     # no bid: excluded
                    ("2026-12-22", "0.08", "0.12", "yes"))    # midpoint exactly 10c: included
    assert [x["market_date"] for x in t] == ["2026-12-19", "2026-12-22"]
    assert t[0]["pnl"] == Decimal("0.15") - Decimal("0.0090")
    assert t[1]["pnl"] < Decimal("-0.92")


def test_leads_hide_results_until_target_then_use_first_dates_only():
    lead = dict(gl.LEADS["daily_2200"], target_dates=3)

    def mk(i, pnl):
        return {"market_date": f"2026-12-2{i}", "won": float(pnl) > 0, "pnl": Decimal(pnl), "pnl_cent": Decimal(pnl)}

    r = gl.evaluate(lead, [mk(0, "0.1"), mk(1, "0.1")])
    assert r == {"status": "WAITING", "dates": 2, "target": 3}
    r = gl.evaluate(lead, [mk(i, "0.1") for i in range(3)] + [mk(5, "-9")])
    assert r["status"] == "PASS" and r["through"] == "2026-12-22" and r["mean_pnl"] == pytest.approx(0.1)
