"""Check A across families: synthetic data only, no network."""

from datetime import datetime

from kalshi_weather import maker_check as M


def test_quiet_windows():
    assert M.quiet_wait(datetime(2026, 12, 21, 10, 0, 5)) == 70
    assert M.quiet_wait(datetime(2026, 12, 21, 10, 26, 10)) == 5          # :25 window, 70 s in
    assert M.quiet_wait(datetime(2026, 12, 21, 10, 26, 20)) == 0
    assert M.quiet_wait(datetime(2026, 12, 21, 10, 7, 0)) == 0


def test_maker_fee_by_type():
    sched = M.fee_schedule({"A": {"fee_type": "quadratic", "fee_multiplier": 1},
                            "B": {"fee_type": "quadratic_with_maker_fees", "fee_multiplier": 1}},
                           [{"series_ticker": "A", "fee_type": "quadratic_with_maker_fees", "fee_multiplier": 1,
                             "scheduled_ts": "2026-10-01T00:00:00Z"}])
    assert M.maker_fee(sched, "A", "2026-09-30T00:00:00Z", 0.5, 10) == 0
    assert M.maker_fee(sched, "A", "2026-10-02T00:00:00Z", 0.5, 10) == M.ceil4(0.0175 * 0.25 * 10) / 10
    assert M.maker_fee(sched, "B", "2026-07-02T00:00:00Z", 0.5, 1) == 0.0044   # 0.004375 rounded up


def test_fills_sides_and_longshots():
    m = {"family": "gas", "ticker": "T", "event": "E", "series": "A", "date": "2026-08-01", "cluster": "gas|2026-08-01",
         "open": "2026-07-30T00:00:00Z", "end": "2026-08-01T00:00:00Z", "settled": "2026-08-01T01:00:00Z", "win": 0}
    trades = {"T": [["2026-07-30T12:00:00Z", "yes", 0.05, 10, False],     # maker sold a YES longshot: +5c
                    ["2026-07-31T12:00:00Z", "no", 0.95, 4, False],       # maker sold a NO longshot at 5c: -95c
                    ["2026-07-31T13:00:00Z", "yes", 0.60, 2, True],       # block: ignored
                    ["2026-08-01T00:00:00Z", "yes", 0.60, 2, False]]}     # at the end: ignored
    fs = M.fills([m], trades, {})
    assert [round(f["pnl"], 2) for f in fs] == [0.05, -0.95]
    assert [f["early"] for f in fs] == [True, False]
    r = M.rules(fs)
    assert len(r["longshot-sellers"]) == 2 and len(r["YES-sellers"]) == 1
    assert abs(M.wci(r["longshot-sellers"])["mean"] - (10 * 0.05 - 4 * 0.95) / 14) < 1e-12


def test_sample_keeps_whole_events():
    ms = [{"event": f"E{i // 3}", "ticker": f"T{i}"} for i in range(30)]
    M.MAX_MARKETS, old = 7, M.MAX_MARKETS
    try:
        got = M.sample(ms)
    finally:
        M.MAX_MARKETS = old
    assert len(got) == 9 and all(sum(g["event"] == e for g in got) == 3 for e in {g["event"] for g in got})
