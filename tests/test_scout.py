"""Offline tests for series_scan, series_report and scout_calibration (no network)."""

from kalshi_weather import scout_calibration as sc
from kalshi_weather import series_report as sr
from kalshi_weather import series_scan as ss


def test_series_of_uses_longest_known_prefix():
    known = {"KXGAS", "KXGAS-MONTH", "KXAAAGASM"}
    assert ss.series_of("KXGAS-MONTH-26JAN", known) == "KXGAS-MONTH"
    assert ss.series_of("KXGAS-26JAN01", known) == "KXGAS"
    assert ss.series_of("AAAGASM-24JAN", known) == "KXAAAGASM"  # legacy ticker without KX
    assert ss.series_of("NEW-26", known) == "NEW"


def test_spread_volume_is_even_and_clipped_to_window():
    from collections import defaultdict
    d = defaultdict(float)
    ss.spread_volume(d, 0, 4 * ss.DAY, 100, 2 * ss.DAY, 10 * ss.DAY)
    assert dict(d) == {2: 25, 3: 25}


def _mk(t, vol="10", st="2026-10-02T00:00:00Z"):
    return {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "volume_fp": vol, "settlement_ts": st,
            "open_time": "2026-10-01T00:00:00Z", "close_time": "2026-10-02T00:00:00Z"}


def test_add_and_merge():
    a, b = ss.new_agg(), ss.new_agg()
    ss.add_market(a, _mk("S-1-A"), 0, 4e9)
    ss.add_market(b, _mk("S-1-B", "0"), 0, 4e9)
    ss.add_market(b, _mk("S-2-A", "5", "2026-10-03T00:00:00Z"), 0, 4e9)
    ss.merge(a, b)
    assert (a["markets"], a["traded"], a["volume"], len(a["events"])) == (3, 2, 15, 2)
    assert a["sample"]["ticker"] == "S-2-A"
    assert [x[1] for x in a["recent"]] == ["S-1-A", "S-2-A", "S-1-B"]


def test_two_sided_spread():
    assert sr.two_sided_spread("0.0400", "0.0700") == 0.03
    assert sr.two_sided_spread("0.0000", "0.0700") is None
    assert sr.two_sided_spread("0.9000", "1.0000") is None
    assert sr.median_gap({1, 8, 15, 29}) == 7


def _sm(t, o, c, result, candles):
    return {"ticker": t, "event_ticker": "E", "open_time": o, "close_time": c, "result": result,
            "candles": candles}


def test_snapshots_use_event_end_not_own_close():
    # A closed early because it was hit. B ran to the scheduled end.
    a = _sm("E-A", "2026-10-01T00:00:00Z", "2026-10-03T00:00:00Z", "yes", [])
    b = _sm("E-B", "2026-10-01T00:00:00Z", "2026-10-11T00:00:00Z", "no", [])
    o, e = sc.event_windows([a, b])["E"]
    t = sc.snapshot_times(o, e)
    end = sc.parse_ts(b["close_time"]).timestamp()
    assert t["final"] == end - 3600
    at = int(t["early"])
    for m in (a, b):
        m.update(event_open=o, event_end=e, candles=[[at - 600, "0.2000", "0.2500", "1"]])
    rows = sc.take([a, b])
    # A was already closed at the halfway point, so it gives no row at all.
    assert {r["ticker"] for r in rows if r["status"] == "ok"} == {"E-B"}
    assert rows[0]["ask"] == 0.25 and rows[0]["win"] == 0


def test_sample_events_keeps_whole_events():
    ms = [{"event_ticker": f"E{i}", "ticker": f"E{i}-{j}", "close_time": f"2026-10-{i + 1:02d}T00:00:00Z"}
          for i in range(10) for j in range(5)]
    got = sc.sample_events(ms, 20)
    assert len(got) == 20 and len({m["event_ticker"] for m in got}) == 4
    assert sc.sample_events(ms, 50) and len(sc.sample_events(ms, 50)) == 50


def test_tight_and_bootstrap():
    r = {"bid": 0.40, "ask": 0.50}
    assert sc.is_tight(r)
    assert not sc.is_tight({"bid": 0.0, "ask": 0.2})
    assert not sc.is_tight({"bid": 0.30, "ask": 0.45})
    m, lo, hi, n = sc.boot_ci([("a", 1.0), ("a", 1.0), ("b", 0.0)], boot=200)
    assert round(m, 3) == 0.667 and lo == 0 and hi == 1 and n == 2


def test_fetch_batched_respects_candle_limit():
    class Fake:
        calls = []

        def get(self, path, params):
            n = len(params["market_tickers"].split(","))
            self.calls.append(n * (params["end_ts"] - params["start_ts"]) / 3600)
            return {"markets": [{"market_ticker": t, "candlesticks": [1]}
                                for t in params["market_tickers"].split(",")]}
    ms = [{"ticker": f"T{i}", "open_time": "2026-11-01T00:00:00Z", "close_time": "2026-12-01T00:00:00Z"}
          for i in range(40)]
    f = Fake()
    assert len(sc.fetch_batched(f, ms)) == 40
    assert max(f.calls) <= 10000 and len(f.calls) > 1


def test_rank_score():
    from kalshi_weather.scout_rank import score
    assert score(3, 1.6, 20, 7, 500) == 9
    assert score(3, 0.2, 3, 31, 5000) == 4   # recent monthly series still gets a pace point
    assert score(2, 0.7, 1, 999, 500) == 5
