"""Offline tests for the TSA model: calendar matching, no look-ahead, scoring."""

import math
from datetime import date, timedelta

import pytest

from kalshi_weather import tsa_model as t

D = timedelta(days=1)


def counts(start=date(2021, 1, 1), end=date(2026, 12, 31), growth=1.0):
    out, d = {}, start
    while d <= end:
        out[d] = int(2_000_000 * (1 + 0.1 * (d.weekday() >= 3)) * growth ** (d.year - start.year))
        d += D
    return out


def test_calendar():
    assert t.easter(2026) == date(2026, 4, 5) and t.easter(2025) == date(2025, 4, 20)
    assert t.nth(2026, 11, 3, 4) == date(2026, 11, 26) and t.last_monday_may(2026) == date(2026, 5, 25)


def test_holidays_match_holidays_and_normal_days_match_normal_days():
    assert t.match(date(2026, 9, 7)) == date(2025, 9, 1)            # Labor Day, 371 days apart
    assert t.match(date(2026, 11, 29)) == date(2025, 11, 30)        # Sunday after Thanksgiving
    assert t.match(date(2026, 1, 2)) == date(2025, 1, 2)            # window runs over New Year
    d = date(2024, 1, 1)
    while d < date(2027, 1, 1):
        m = t.match(d)
        assert bool(t.holiday(d)) == bool(t.holiday(m)), d
        if not t.holiday(d):
            assert m.weekday() == d.weekday()
        d += D


def test_weekend_counts_wait_for_next_publication_day():
    assert t.rule_known(date(2026, 12, 11)) == t.et(date(2026, 12, 14), 12)   # Friday -> Monday
    assert t.rule_known(date(2026, 10, 9)) == t.et(date(2026, 10, 13), 12)    # Columbus Day weekend
    late = t.et(date(2026, 12, 16), 9)
    assert t.Model(counts(), {date(2026, 12, 14): late}).known_at[date(2026, 12, 14)] == late


def test_no_look_ahead():
    """Changing any count not yet public at the snapshot must not change forecast or errors."""
    sunday, snap = date(2026, 12, 13), (5, 13)
    at = t.et(date(2026, 12, 12), 13)
    a = counts(growth=1.02)
    b = {d: n if t.rule_known(d) <= at else n * 3 for d, n in a.items()}
    ma, mb = t.Model(a), t.Model(b)
    assert b != a
    assert ma.forecast("W", sunday, snap) == mb.forecast("W", sunday, snap)
    assert ma.errors("W", sunday, snap, "primary") == mb.errors("W", sunday, snap, "primary")
    day, at = date(2026, 12, 12), t.et(date(2026, 12, 12), 21)
    b = {d: n if t.rule_known(d) <= at else n * 3 for d, n in a.items()}
    assert ma.forecast("D", day, (0, 21)) == t.Model(b).forecast("D", day, (0, 21))
    assert ma.errors("D", day, (0, 21), "primary") == t.Model(b).errors("D", day, (0, 21), "primary")


def test_forecast_exact_when_pattern_repeats():
    m = t.Model(counts(growth=1.05))
    f = m.forecast("W", date(2026, 10, 4), (0, 13))
    assert math.isclose(f["primary"], m.actual("W", date(2026, 10, 4)), rel_tol=1e-3)


def test_probability_and_scoring():
    errs = [-.02, -.01, 0, .01, .02]
    assert t.prob_above(1.0, 1.2, errs) > .99 and t.prob_above(1.2, 1.0, errs) < .01
    rows = [{"date": date(2026, 12, 6) + D * 7 * i, "snap": (0, 13), "main": True, "mid": .5, "y": 1,
             "primary": .9} for i in range(3)]
    c = t.compare(rows, "primary")
    assert c["weeks"] == 3 and c["brier_diff"] < 0 and c["logloss_hi"] < 0


def test_strike_falls_back_to_ticker():
    assert t.strike({"floor_strike": None, "ticker": "KXTSAW-25JAN26-A2.05"}) == pytest.approx(2_050_000)
    assert t.strike({"floor_strike": "2600000", "ticker": "x"}) == 2_600_000
