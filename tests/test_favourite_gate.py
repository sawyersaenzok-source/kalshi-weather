"""Offline tests for Gate 4 (kalshi_weather.favourite_gate). No live API calls."""

from datetime import date

from kalshi_weather import favourite_gate as fg

SCHED = fg.fee_schedule({"KXHIGHNY": {"fee_type": "quadratic", "fee_multiplier": 1}}, [])


def mk(ticker, day, result="yes", close="2027-01-02T05:00:00Z"):
    return {"ticker": ticker, "series": "KXHIGHNY", "day": day, "close_time": close, "result": result,
            "settlement_ts": "2027-01-02T15:00:00Z"}


def test_market_day():
    assert fg.market_day("KXHIGHNY-27JAN05") == date(2027, 1, 5)
    assert fg.market_day("KXHIGHTSFO-27DEC31") == date(2027, 12, 31)
    assert fg.market_day("KXHIGHNY") is None


def test_cell_keeps_only_no_takers_under_10c_before_close():
    m = mk("A", "2027-01-01", "yes")
    trades = {"A": [
        ["2027-01-01T12:00:00Z", "no", 0.95, 10, False],    # kept: maker bought YES at 95c, won 5c
        ["2027-01-01T12:00:00Z", "no", 0.89, 10, False],    # NO at 11c: not a longshot
        ["2027-01-01T12:00:00Z", "yes", 0.95, 10, False],   # taker bought YES: other cell
        ["2027-01-01T12:00:00Z", "no", 0.97, 10, True],     # block trade
        ["2027-01-02T06:00:00Z", "no", 0.97, 10, False],    # after close
    ]}
    (f,) = fg.cell_fills([m], trades, SCHED)
    assert abs(f["pnl"] - 0.05) < 1e-9 and f["n"] == 10
    edge = fg.cell_fills([m], {"A": [["2027-01-01T12:00:00Z", "no", 0.90, 1, False]]}, SCHED)
    assert len(edge) == 1                                   # as in Check A: 1 - 0.9 < 0.1 in floating point
    lose = fg.cell_fills([mk("B", "2027-01-01", "no")], {"B": [["2027-01-01T12:00:00Z", "no", 0.95, 4, False]]}, SCHED)
    assert abs(lose[0]["pnl"] + 0.95) < 1e-9


def test_maker_fee_applies_by_series_type():
    sched = fg.fee_schedule({"KXHIGHNY": {"fee_type": "quadratic_with_maker_fees", "fee_multiplier": 1}}, [])
    (f,) = fg.cell_fills([mk("A", "2027-01-01")], {"A": [["2027-01-01T12:00:00Z", "no", 0.95, 100, False]]}, sched)
    assert abs(f["pnl"] - (0.05 - 0.0175 * 0.95 * 0.05)) < 1e-4


def test_days_stop_at_first_unsettled_date_and_at_n_days():
    ms = [mk(f"T{i}", f"2027-01-{i:02d}") for i in range(1, 6)]
    fills = [{"day": m["day"]} for m in ms if m["day"] != "2027-01-02"]          # Jan 2 has no cell fill
    assert fg.qualifying_days(ms, fills) == ["2027-01-01", "2027-01-03", "2027-01-04", "2027-01-05"]
    ms[3]["result"] = ""                                                        # Jan 4 still open
    assert fg.qualifying_days(ms, fills) == ["2027-01-01", "2027-01-03"]
    many = [mk(f"T{i}", f"2027-{1 + i // 28:02d}-{1 + i % 28:02d}") for i in range(40)]
    assert len(fg.qualifying_days(many, [{"day": m["day"]} for m in many])) == fg.N_DAYS


def test_verdicts_and_scoring_rules():
    days = [f"2027-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(fg.N_DAYS)]
    ms = [mk(f"T{i}", d) for i, d in enumerate(days)]
    win = [{"day": d, "series": "KXHIGHNY", "ticker": f"T{i}", "n": 10, "pnl": 0.03} for i, d in enumerate(days)]
    assert fg.evaluate(ms, win)["verdict"] == "PASS"
    lose = [dict(f, pnl=-0.01) for f in win]
    assert fg.evaluate(ms, lose)["verdict"] == "FAIL"
    assert fg.evaluate(ms[:5], win[:5])["verdict"] == "NOT ENOUGH DATA"
    assert not fg.may_score(fg.N_DAYS - 1, date(2027, 6, 1))
    assert fg.may_score(fg.N_DAYS, date(2027, 2, 1)) and fg.may_score(0, fg.DEADLINE)


def test_fetch_stops_once_enough_days_have_fills(tmp_path):
    class Fake:
        def __init__(self):
            self.trade_calls = []

        def paginate(self, path, params, key="markets"):
            if key == "trades":
                self.trade_calls.append(params["ticker"])
                yield {"created_time": "2027-01-01T12:00:00Z", "taker_side": "no", "yes_price_dollars": "0.95",
                       "count_fp": "5", "is_block_trade": False}
                return
            if path == "/markets" and params["series_ticker"] == "KXHIGHNY":
                for i in range(1, 29):
                    for j in range(2):
                        yield {"ticker": f"KXHIGHNY-27FEB{i:02d}-B{j}", "event_ticker": f"KXHIGHNY-27FEB{i:02d}",
                               "close_time": "2027-03-01T05:00:00Z", "result": "yes", "status": "finalized",
                               "settlement_ts": "2027-03-01T15:00:00Z"}
                for i in range(1, 32):
                    yield {"ticker": f"KXHIGHNY-27JAN{i:02d}-B0", "event_ticker": f"KXHIGHNY-27JAN{i:02d}",
                           "close_time": "2027-02-01T05:00:00Z", "result": "yes", "status": "finalized",
                           "settlement_ts": "2027-02-01T15:00:00Z"}
                yield {"ticker": "KXHIGHNY-26DEC31-B0", "event_ticker": "KXHIGHNY-26DEC31",
                       "close_time": "2027-01-01T05:00:00Z", "result": "yes", "status": "finalized",
                       "settlement_ts": "2027-01-01T15:00:00Z"}

        def get(self, path, params=None):
            if path == "/historical/cutoff":
                return {"market_settled_ts": "2026-12-01T00:00:00Z"}
            if path == "/series/fee_changes":
                return {"series_fee_change_arr": []}
            return {"series": {"fee_type": "quadratic", "fee_multiplier": 1}}

    c = Fake()
    ms, series, trades = fg.fetch(tmp_path, client=c)
    assert all(m["day"] >= "2027-01-01" for m in ms)                  # the Dec 31 market is left out
    assert len(c.trade_calls) == fg.N_DAYS                             # Jan 1-30 only, then it stops
    assert max(c.trade_calls) == "KXHIGHNY-27JAN30-B0"
    fills = fg.cell_fills(ms, trades, fg.fee_schedule(series["series"], series["fee_changes"]))
    assert len(fg.qualifying_days(ms, fills)) == fg.N_DAYS
    assert (tmp_path / "data.json.gz").exists()


def test_lock_matches():
    assert fg.changed_files() == []
