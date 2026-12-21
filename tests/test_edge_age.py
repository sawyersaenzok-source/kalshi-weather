"""Synthetic markets with a known cause: the comparison must name it, and must say so when it can't."""

import random
from datetime import date, timedelta

import pytest

from kalshi_weather import edge_age as e


def world(edge, monkeypatch, listings=None, seed=1):
    monkeypatch.setattr(e, "BOOT", 300)
    rng, rows = random.Random(seed), []
    listings = listings or [date(2025, 9, 1) + timedelta(days=5 * i) for i in range(80)]
    for u, first in enumerate(listings):
        for k in range(1, 9):
            d = first + timedelta(days=45 * k)
            if d > date(2026, 12, 18):
                break
            age = (d - first).days
            y = edge(age, d) + rng.gauss(0, 0.05)
            rows.append({"family": "x", "unit": u, "date": d.isoformat(), "age": age, "censored": False,
                         "cluster": f"{u}|{d}", "w": 1.0, "y": y})
    return rows


@pytest.mark.parametrize("edge,want", [
    (lambda age, d: 0.08 if d < date(2026, 7, 1) else 0.0, "calendar"),
    (lambda age, d: 0.08 if age < 120 else 0.0, "novelty"),
    (lambda age, d: 0.04, "can't tell"),
])
def test_names_the_true_cause(edge, want, monkeypatch):
    r = e.two_by_two(world(edge, monkeypatch))
    assert e.verdict(r["D"]) == want


def test_all_listed_at_once_cannot_be_tested(monkeypatch):
    rows = world(lambda a, d: 0.08 if a < 120 else 0.0, monkeypatch, [date(2026, 3, 1)] * 40)
    assert e.verdict(e.two_by_two(rows).get("D")) == "can't be tested"


def test_censored_units_count_as_old_only_past_the_threshold():
    r = {"age": 60, "censored": True, "date": "2026-05-01"}
    assert e.cell(r) is None
    assert e.cell({**r, "age": 130}) == "OE"
    assert e.cell({**r, "censored": False}) == "YE"
    assert e.cell({**r, "censored": False, "date": "2026-07-01"}) == "YL"


def test_regression_recovers_both_slopes(monkeypatch):
    rows = world(lambda a, d: -0.01 * a / 90 - 0.03 * (d - date(2026, 7, 1)).days / 90, monkeypatch)
    o = e.ols2(rows)
    assert abs(o["age per 90 d"][0] + 0.01) < 0.01 and abs(o["calendar per 90 d"][0] + 0.03) < 0.01
