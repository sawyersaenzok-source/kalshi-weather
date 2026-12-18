from datetime import date, datetime, timezone
from decimal import Decimal

from kalshi_weather import calibration as c


def test_snapshot_times_follow_new_york_clock():
    # EST in winter, EDT in summer
    assert c.snapshot_utc(date(2026, 1, 15), -1, 11) == datetime(2026, 1, 14, 16, tzinfo=timezone.utc)
    assert c.snapshot_utc(date(2026, 7, 4), 0, 8) == datetime(2026, 7, 4, 12, tzinfo=timezone.utc)


def test_bucket_edges():
    assert c.bucket(Decimal("0.0100")) == 0
    assert c.bucket(Decimal("0.0999")) == 0
    assert c.bucket(Decimal("0.1000")) == 1
    assert c.bucket(Decimal("0.9900")) == 9
    assert c.bucket_label(3) == "30-40c"


def test_period_split():
    assert c.period(date(2026, 8, 13)) == "NWS"
    assert c.period(date(2026, 8, 14)) == "TWC"


def test_price_at_uses_latest_candle_within_staleness():
    at = datetime(2026, 1, 14, 16, tzinfo=timezone.utc)
    t = int(at.timestamp())
    candles = [(t - 7200, "0.20"), (t - 3600, "0.25"), (t + 3600, "0.90")]  # the future one must be ignored
    assert c.price_at(candles, at) == (t - 3600, "0.25")
    assert c.price_at([(t - 3 * 3600, "0.20")], at) is None  # too stale


def test_take_snapshots_statuses():
    m = {"ticker": "T", "market_date": "2026-01-15", "result": "yes",
         "open_time": "2026-01-14T15:00:00Z", "close_time": "2026-01-16T04:59:00Z"}
    at = [int(c.snapshot_utc(date(2026, 1, 15), off, h).timestamp()) for _, off, h in c.SNAPSHOTS]
    candles = {"T": [(at[0], "0.30"), (at[1], "1.0000")]}  # third snapshot has no candle
    got = [(row["snapshot"], status, row["yes_ask"]) for row, status in c.take_snapshots([m], candles)]
    assert got == [("D-1 11:00 ET", "ok", "0.30"), ("D-1 18:00 ET", "no ask", "1.0000"), ("D 08:00 ET", "no candle", "")]
    late = {**m, "open_time": "2026-01-14T18:13:00Z"}  # opened after the 11:00 snapshot
    assert next(c.take_snapshots([late], candles))[1] == "not trading"


def test_calibration_table_and_wilson():
    snaps = [{"period": "NWS", "snapshot": "D 08:00 ET", "yes_ask": p, "result": r}
             for p, r in [("0.05", "no"), ("0.07", "yes"), ("0.95", "yes")]]
    t = {r["bucket"]: r for r in c.calibration_table(snaps)}
    assert t["0-10c"]["n"] == 2 and t["0-10c"]["wins"] == 1 and t["0-10c"]["avg_price"] == 0.06
    assert t["90-100c"]["win_rate"] == 1.0
    lo, hi = c.wilson(1, 2)
    assert 0 < lo < 0.5 < hi < 1


def test_snapshot_time_zone_is_a_parameter():
    from zoneinfo import ZoneInfo
    chi = ZoneInfo("America/Chicago")
    assert c.snapshot_utc(date(2026, 1, 15), -1, 11, chi) == datetime(2026, 1, 14, 17, tzinfo=timezone.utc)
