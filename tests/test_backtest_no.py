from datetime import date
from decimal import Decimal

from kalshi_weather import backtest_no as b
from kalshi_weather.calibration import snapshot_utc


def test_taker_fee_matches_kalshi_table_in_cents():
    # Kalshi fee schedule table: 1 contract at $0.95 -> $0.01, at $0.50 -> $0.02
    assert b.taker_fee(Decimal("0.95"), 1, "cent") == Decimal("0.01")
    assert b.taker_fee(Decimal("0.50"), 1, "cent") == Decimal("0.02")
    assert b.taker_fee(Decimal("0.20"), 100, "cent") == Decimal("1.12")
    assert b.taker_fee(Decimal("0.95"), 1, "centicent") == Decimal("0.0034")  # 0.003325 up


def test_parse_cli_time():
    assert b.parse_cli_time("1259 AM") == (0, 59)
    assert b.parse_cli_time("250 PM") == (14, 50)
    assert b.parse_cli_time("1205 PM") == (12, 5)
    assert b.parse_cli_time("MM") is None


def _market(result):
    return {"ticker": "T", "market_date": "2026-01-15", "result": result, "yes_sub_title": "49° or above",
            "open_time": "2026-01-14T15:00:00Z", "close_time": "2026-01-16T04:59:00Z", "expiration_value": "47.00"}


def _candles(ask, bid):
    ts = [int(snapshot_utc(date(2026, 1, 15), off, h).timestamp()) for _, off, h in b.SNAPSHOTS]
    return {"T": [{"ts": t, "ask": ask, "bid": bid, "vol": "10.00", "oi": "500.00"} for t in ts]}


def test_buys_no_at_one_minus_yes_bid_and_scores_with_fee():
    trades, _ = b.build_trades([_market("no")], _candles("0.0500", "0.0300"), {"2026-01-15": {"high": 47, "high_time": "1201 AM"}})
    assert len(trades) == 3
    t = trades[0]
    assert t["no_price"] == "0.9700" and t["fee_cent"] == "0.01"
    assert Decimal(t["pnl_cent"]) == Decimal("0.02")
    assert t["early_high"] == "yes"
    lost, _ = b.build_trades([_market("yes")], _candles("0.0500", "0.0300"), {})
    assert Decimal(lost[0]["pnl_cent"]) == Decimal("-0.98")


def test_skips_without_no_offer_or_when_yes_ask_too_high():
    trades, skipped = b.build_trades([_market("no")], _candles("0.0500", "0.0000"), {})
    assert trades == [] and sum(skipped.values()) == 3
    trades, _ = b.build_trades([_market("no")], _candles("0.1000", "0.0800"), {})
    assert trades == []


def test_summary_worst_day_and_roc():
    ts = [{"market_date": "d1", "result": "no", "no_price": "0.97", "fee_cent": "0.01", "pnl_cent": "0.02"},
          {"market_date": "d2", "result": "yes", "no_price": "0.97", "fee_cent": "0.01", "pnl_cent": "-0.98"}]
    s = b.summarize(ts, "cent")
    assert s["pnl"] == Decimal("-0.96") and s["worst_day"] == "d2" and s["capital"] == Decimal("1.96")


def test_city_rank_and_holds_up():
    from kalshi_weather.city_compare import holds_up, rank
    rows = [{"series": s, "u10_gap_pp": g, "median_spread_c": sp, "median_daily_volume": v, "no_roc_pct": roc}
            for s, g, sp, v, roc in [("A", -2.0, 1.0, 1000, 1.0), ("B", 0.5, 3.0, 100, -1.0)]]
    assert [r["series"] for r in rank(rows)] == ["A", "B"]
    train = {"median_spread_c": 1.0, "median_daily_volume": 1000}
    good = {"u10_gap_pp": -1.0, "no_pnl": 0.5, "median_spread_c": 2.0, "median_daily_volume": 500}
    assert holds_up(train, good) == (True, [])
    bad = {**good, "no_pnl": -0.1, "median_spread_c": 2.5}
    ok, why = holds_up(train, bad)
    assert not ok and len(why) == 2
