"""Offline tests for kalshi_weather.forecasts, using recorded IEM responses.

Fixtures cover target day 2026-01-15, when Central Park's 47F high came just
after midnight and the daytime forecasts were about 43F.
"""

from datetime import date, datetime, timezone
from pathlib import Path

from kalshi_weather import forecasts as f

FIX = Path(__file__).parent / "fixtures"
D = date(2026, 1, 15)


def mos(model):
    return f.parse_mos_csv((FIX / f"iem_mos_{model.lower()}_20260115.csv").read_text(encoding="utf-8"))


def rows(model):
    return {r["runtime_utc"]: r for r in f.forecast_rows(model, mos(model), [D])}


def test_climate_window_is_standard_time_in_both_periods():
    for d in (date(2026, 1, 15), date(2026, 7, 4), date(2026, 8, 14), date(2026, 10, 15)):
        start, end, _ = f.climate_window(d)
        assert start == datetime(d.year, d.month, d.day, 5, tzinfo=timezone.utc)
        assert (end - start).days == 1
    assert f.climate_window(date(2026, 8, 13))[2] == "NWS CLI"
    assert f.climate_window(date(2026, 8, 14))[2].startswith("The Weather Company")


def test_gfs_daytime_max_per_run():
    r = rows("GFS")
    got = {k: v["daytime_max_f"] for k, v in r.items() if v["daytime_max_f"] != ""}
    assert got == {
        "2026-01-13T18:00:00Z": 36.0,  # earliest run kept: 18Z two days before
        "2026-01-14T00:00:00Z": 39.0, "2026-01-14T06:00:00Z": 41.0,
        "2026-01-14T12:00:00Z": 43.0, "2026-01-14T18:00:00Z": 44.0,
        "2026-01-15T00:00:00Z": 43.0, "2026-01-15T06:00:00Z": 44.0,
    }
    assert all(v["daytime_max_valid_utc"] == "2026-01-16T00:00:00Z" for v in r.values() if v["daytime_max_f"] != "")


def test_nbm_daytime_max_spread_and_hourly_window():
    r = rows("NBS")["2026-01-14T19:00:00Z"]
    assert r["daytime_max_f"] == 43.0 and r["daytime_max_sd_f"] == 2.0
    # 3-hourly temps 06Z Jan 15 .. 03Z Jan 16: 45 43 42 40 39 35 31 28
    assert r["max_hourly_in_climate_day_f"] == 45.0
    assert r["hourly_points_in_window"] == r["hourly_points_expected"] == 8


def test_hourly_max_never_uses_points_before_the_run():
    r = rows("NBS")["2026-01-15T13:00:00Z"]  # starts inside the climate day
    assert 0 < r["hourly_points_in_window"] < r["hourly_points_expected"]
    assert r["daytime_max_f"] == ""  # its first max is for Jan 16


def test_available_at_and_issue_day_offset():
    g = rows("GFS")
    assert g["2026-01-14T12:00:00Z"]["available_at_utc"] == "2026-01-14T17:00:00Z"
    assert g["2026-01-14T12:00:00Z"]["issue_day_offset"] == -1  # noon EST the day before
    assert g["2026-01-15T00:00:00Z"]["issue_day_offset"] == 0   # out at midnight EST
    assert g["2026-01-15T06:00:00Z"]["issue_day_offset"] == 0   # 6 AM EST
    n = rows("NBS")
    assert n["2026-01-14T13:00:00Z"]["available_at_utc"] == "2026-01-14T16:00:00Z"
    for r in list(g.values()) + list(n.values()):
        assert r["available_at_utc"] > r["runtime_utc"]


def test_run_window_excludes_later_runs():
    late = [{**x, "runtime": "2026-01-15 18:00:00"} for x in mos("GFS") if x["runtime"] == "2026-01-15 12:00:00"]
    assert not any(r["runtime_utc"] == "2026-01-15T18:00:00Z" for r in f.forecast_rows("GFS", mos("GFS") + late, [D]))


def test_run_end_to_end(tmp_path):
    class FakeIEM:
        def __init__(self):
            self.calls = []

        def mos_csv(self, model, sts, ets):
            self.calls.append((model, sts, ets))
            return (FIX / f"iem_mos_{model.lower()}_20260115.csv").read_text(encoding="utf-8")

    client = FakeIEM()
    res = f.run(D, D, tmp_path, client=client)
    assert [c[0] for c in client.calls] == ["GFS", "NBS"]
    assert res["path"].exists()
    assert {r["model"] for r in res["rows"]} == {"GFS", "NBS"}
    cov = f.coverage_report(res["rows"], res["targets"])
    assert all("1/1" in line for line in cov), cov
