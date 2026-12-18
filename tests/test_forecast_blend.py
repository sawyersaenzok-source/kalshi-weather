"""Offline tests for kalshi_weather.forecast_blend, using synthetic rows."""

from datetime import date, timedelta

import pytest

from kalshi_weather import forecast_blend as fb
from kalshi_weather import forecast_model as fm


def row(d, win, p_market, p_model, snap=fm.SNAPS[0]):
    return {"market_date": d.isoformat(), "period": "NWS", "snapshot": snap,
            "_win": win, "_p_market": p_market, "_p_model": p_model}


SHARP_RIGHT = [0.05, 0.85, 0.05, 0.05]
FLAT = [0.25, 0.25, 0.25, 0.25]


def test_mix():
    assert fb.mix([1, 0], [0, 1], 0.25) == pytest.approx([0.25, 0.75])


def test_best_w_trusts_whichever_source_is_right():
    start = date(2026, 1, 1)
    good_market = [row(start + timedelta(days=i), 1, SHARP_RIGHT, FLAT) for i in range(40)]
    assert fb.best_w(good_market) == 1.0
    good_model = [row(start + timedelta(days=i), 1, FLAT, SHARP_RIGHT) for i in range(40)]
    assert fb.best_w(good_model) == 0.0


def test_best_w_ties_go_to_market():
    same = [row(date(2026, 1, 1), 0, FLAT, FLAT)]
    assert fb.best_w(same) == 1.0


def test_walk_forward_ignores_unsettled_days_and_needs_history():
    start = date(2026, 1, 1)
    n = fb.MIN_PAST_DAYS + fb.SETTLE_LAG_DAYS + 5
    rows = [row(start + timedelta(days=i), 1, SHARP_RIGHT, FLAT) for i in range(n)]
    out = fb.blend_rows(rows, {})
    first = date.fromisoformat(out[0]["market_date"])
    assert (first - start).days == fb.MIN_PAST_DAYS + fb.SETTLE_LAG_DAYS - 1
    assert out[0]["n_past"] == fb.MIN_PAST_DAYS

    # make the two most recent days (D-1, D) favour the model strongly: day D's w must not move
    target = out[-1]["market_date"]
    t = date.fromisoformat(target)
    rows2 = [dict(r) for r in rows]
    for r in rows2:
        if r["market_date"] in (target, (t - timedelta(days=1)).isoformat()):
            r["_p_market"], r["_p_model"] = FLAT, SHARP_RIGHT
    w1 = next(r["w"] for r in out if r["market_date"] == target)
    w2 = next(r["w"] for r in fb.blend_rows(rows2, {}) if r["market_date"] == target)
    assert w1 == w2 == 1.0


def test_blend_equals_market_when_w_is_one():
    start = date(2026, 1, 1)
    rows = [row(start + timedelta(days=i), 1, SHARP_RIGHT, FLAT) for i in range(40)]
    out = fb.blend_rows(rows, {})
    assert all(r["w"] == 1.0 and r["brier_blend"] == r["brier_market"] for r in out)
    c = fb.compare(out)
    assert c["brier_diff"] == 0 and c["logloss_diff"] == 0
