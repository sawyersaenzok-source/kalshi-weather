"""Offline tests for kalshi_weather.forecast_model, using small synthetic inputs."""

import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from kalshi_weather import forecast_model as fm
from kalshi_weather.calibration import snapshot_utc

UTC = timezone.utc


def brackets(winner_lo=45):
    """<=42 | 43-44 | 45-46 | 47-48 | 49-50 | >=51, like a real KXHIGHNY day."""
    spec = [(None, 42), (43, 44), (45, 46), (47, 48), (49, 50), (51, None)]
    return [{"ticker": f"T{i}", "lo": lo, "hi": hi, "yes_sub_title": f"{lo}-{hi}",
             "result": "yes" if lo == winner_lo else "no", "expiration_value": "",
             "open_time": "2000-01-01T00:00:00Z", "close_time": "2100-01-01T00:00:00Z"}
            for i, (lo, hi) in enumerate(spec)]


def test_model_probs_integrate_whole_degree_brackets():
    ms = brackets()
    p = fm.model_probs(ms, mu=45.5, sigma=2.0)
    assert sum(p) == pytest.approx(1.0)
    # 45-46 bracket is (44.5, 46.5): +-0.5 sigma around mu
    assert p[2] == pytest.approx(fm.phi(0.5) - fm.phi(-0.5))
    assert p[2] == max(p)
    assert p[0] == pytest.approx(fm.phi((42.5 - 45.5) / 2))          # open lower end
    assert p[5] == pytest.approx(1 - fm.phi((50.5 - 45.5) / 2))      # open upper end


def test_scores():
    p = [0.0, 0.1, 0.7, 0.2, 0.0, 0.0]
    assert fm.brier(p, 2) == pytest.approx(0.01 + 0.09 + 0.04)
    assert fm.logloss(p, 2) == pytest.approx(-math.log(0.7))
    assert fm.logloss(p, 0) == pytest.approx(-math.log(fm.EPS))      # clipped, not infinite


def test_feature_at_respects_available_at():
    d = date(2026, 3, 10)
    t = datetime(2026, 3, 9, 16, tzinfo=UTC)
    fc = {(d, "NBS"): [{"available_at": t - timedelta(hours=1), "runtime": "a", "feature": 50.0},
                       {"available_at": t, "runtime": "b", "feature": 52.0},
                       {"available_at": t + timedelta(minutes=1), "runtime": "c", "feature": 60.0}],
          (d, "GFS"): [{"available_at": t - timedelta(hours=2), "runtime": "x", "feature": 48.0}]}
    assert fm.feature_at(fc, d, "NBS", t) == 52.0                    # c is not out yet
    assert fm.feature_at(fc, d, "BLEND", t) == 50.0
    assert fm.feature_at(fc, d, "NBS", t - timedelta(hours=2)) is None
    assert fm.feature_at(fc, d, "BLEND", t - timedelta(hours=2)) is None


def test_market_probs_normalize_mids_and_treat_no_ask_as_one():
    ms = brackets()
    at = datetime(2026, 3, 9, 16, tzinfo=UTC)
    ts = int(at.timestamp())
    quotes = [("0", "0.02"), ("0.05", "0.07"), ("0.40", "0.44"), ("0.30", "0.34"),
              ("0.08", "0.10"), ("0.02", "1.0000")]
    candles = {m["ticker"]: [{"ts": ts, "bid": b, "ask": a, "vol": "", "oi": ""}]
               for m, (b, a) in zip(ms, quotes)}
    p, q = fm.market_probs(ms, candles, at)
    mids = [0.01, 0.06, 0.42, 0.32, 0.09, 0.51]
    assert p == pytest.approx([x / sum(mids) for x in mids])
    del candles["T3"]
    assert fm.market_probs(ms, candles, at) is None                  # incomplete day is skipped


def _day_inputs(n_days, start=date(2026, 1, 1)):
    """Every day settles at 45; NBM says 45 + err_i, GFS says 45 - err_i."""
    days, fc, highs, candles = {}, {}, {}, {}
    for i in range(n_days):
        d = start + timedelta(days=i)
        ms = brackets(45)
        for m in ms:
            m["ticker"] = f"{d}-{m['ticker']}"
        days[d] = ms
        highs[d] = 45.0
        err = (-1) ** i * (1 + i % 3)
        for model, sign in (("NBS", 1), ("GFS", -1)):
            fc[(d, model)] = [{"available_at": datetime(2000, 1, 1, tzinfo=UTC), "runtime": "r",
                               "feature": 45.0 + sign * err}]
        for m in ms:
            candles[m["ticker"]] = [{"ts": int(snapshot_utc(d, off, h).timestamp()), "bid": "0.10",
                                     "ask": "0.12", "vol": "", "oi": ""}
                                    for _, off, h in fm.SNAPSHOTS]
    return days, candles, fc, highs


def test_walk_forward_uses_only_settled_days_in_window():
    n = fm.MIN_TRAIN + fm.SETTLE_LAG_DAYS + 70
    days, candles, fc, highs = _day_inputs(n)
    rows, errs, _, _ = fm.build(days, candles, fc, highs)
    first = min(date.fromisoformat(r["market_date"]) for r in rows)
    # first scored day is the first with MIN_TRAIN settled days at least SETTLE_LAG_DAYS back
    assert (first - min(days)).days == fm.MIN_TRAIN + fm.SETTLE_LAG_DAYS - 1
    assert max(r["n_train"] for r in rows) == fm.WINDOW_DAYS

    # changing the outcome of day D and D-1 must not change day D's model
    target = min(days) + timedelta(days=60)
    before = {(r["snapshot"], r["model"]): r["probs_model"] for r in rows if r["market_date"] == str(target)}
    highs2 = dict(highs)
    highs2[target] = 80.0
    highs2[target - timedelta(days=1)] = 80.0
    rows2, _, _, _ = fm.build(days, candles, fc, highs2)
    after = {(r["snapshot"], r["model"]): r["probs_model"] for r in rows2 if r["market_date"] == str(target)}
    assert before == after
    # ...but day D+1 does see D-1
    nxt = str(target + timedelta(days=1))
    assert any(r["probs_model"] != s["probs_model"] for r in rows for s in rows2
               if r["market_date"] == s["market_date"] == nxt and r["model"] == s["model"]
               and r["snapshot"] == s["snapshot"])


def test_blend_cancels_opposite_errors():
    days, candles, fc, highs = _day_inputs(40)
    rows, errs, _, _ = fm.build(days, candles, fc, highs)
    blend = [r for r in rows if r["model"] == "BLEND"]
    assert blend and all(r["sigma_f"] == fm.SIGMA_FLOOR for r in blend)
    assert all(r["bias_f"] == 0 for r in blend)


def test_backtest_trades_only_when_edge_beats_fee_plus_2c():
    d = date(2026, 3, 10)
    ms = brackets(45)
    days = {d: ms}
    p_model = [0.01, 0.05, 0.60, 0.30, 0.03, 0.01]
    quotes = [{"bid": Decimal("0"), "ask": Decimal("0.02")},         # YES edge -0.01: none
              {"bid": Decimal("0.10"), "ask": Decimal("0.12")},      # NO: 0.95 - 0.90 = 0.05 > fee + 0.02
              {"bid": Decimal("0.50"), "ask": Decimal("0.55")},      # YES: 0.05 > 0.0174 + 0.02
              {"bid": Decimal("0.28"), "ask": Decimal("0.31")},      # neither side clears
              {"bid": Decimal("0.03"), "ask": Decimal("0.04")},      # NO edge 0.00: none
              {"bid": Decimal("0"), "ask": Decimal("1.00")}]         # no quotes at all
    row = {"model": fm.PRIMARY, "market_date": d.isoformat(), "period": "NWS",
           "snapshot": fm.SNAPS[0], "_p_model": p_model}
    trades = fm.backtest([row], days, {(d, fm.SNAPS[0]): quotes})
    got = {(t["ticker"], t["side"]) for t in trades}
    assert got == {("T1", "NO"), ("T2", "YES")}
    yes = next(t for t in trades if t["side"] == "YES")
    assert Decimal(yes["fee"]) == Decimal("0.0174")                  # 0.07*0.55*0.45 -> $0.0001
    assert Decimal(yes["pnl"]) == 1 - Decimal("0.55") - Decimal("0.0174")
    no = next(t for t in trades if t["side"] == "NO")
    assert Decimal(no["pnl"]) == 1 - Decimal("0.90") - Decimal(no["fee"])


def test_settled_highs_fall_back_to_cli_only_inside_winning_bracket():
    d1, d2, d3 = date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)
    days = {d1: brackets(45), d2: brackets(45), d3: brackets(45)}
    days[d1][0]["expiration_value"] = "46.00"
    cli = {"2026-01-02": {"high": 46}, "2026-01-03": {"high": 49}}
    assert fm.settled_highs(days, cli) == {d1: 46.0, d2: 46.0}
