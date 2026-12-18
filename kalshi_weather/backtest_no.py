"""Backtest: buy NO on NYC daily-high brackets whose YES ask is under 10 cents.

PAPER ANALYSIS ONLY: reads saved CSVs, places nothing.

At each snapshot time (see calibration.SNAPSHOTS), every bracket with a YES ask
below 10c buys one NO contract at the real NO ask, 1 - yes_bid, taken from the
same hourly candle as the YES ask. A yes_bid of 0 means nobody offered NO, so
there is no trade. Each snapshot is a separate strategy.

Fees: Kalshi taker fee 0.07 * C * P * (1 - P), P the price paid (multiplier 1
for KXHIGHNY; no settlement fee). Rounding depends on the account:
  - "cent": fee rounded up to the next $0.01 per order (members whose balance
    is kept in whole cents, and the fee-schedule PDF's own table).
  - "centicent": fee + cost rounded up to $0.0001 (direct members, per
    docs.kalshi.com getting_started/fee_rounding).
Kalshi doesn't say when the $0.0001 rule began, so both are reported; "cent"
is the conservative default.

Liquidity: hourly candles have traded volume and open interest, not order-book
depth, so the size reported is what traded, not what was resting at our price.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from zoneinfo import ZoneInfo

from kalshi_weather.calibration import MAX_STALENESS, NY, SNAPSHOTS, period, snapshot_utc

YES_ASK_MAX = Decimal("0.10")
TAKER_RATE = Decimal("0.07")
FEE_ROUNDING = {"cent": Decimal("0.01"), "centicent": Decimal("0.0001")}

TRADE_COLUMNS = [
    "market_date", "period", "snapshot", "ticker", "yes_sub_title", "yes_ask", "yes_bid",
    "no_price", "fee_cent", "fee_centicent", "result", "pnl_cent", "pnl_centicent",
    "settled_high", "cli_high_time", "early_high", "volume_snapshot_hour",
    "volume_next_3h", "open_interest",
]


def taker_fee(price: Decimal, contracts: int = 1, rounding: str = "cent") -> Decimal:
    """Kalshi general taker fee, rounded up to the account's precision."""
    raw = TAKER_RATE * contracts * price * (1 - price)
    step = FEE_ROUNDING[rounding]
    return (raw / step).to_integral_value(rounding=ROUND_CEILING) * step


def parse_cli_time(s: str | None) -> tuple[int, int] | None:
    """'1259 AM' -> (0, 59); '250 PM' -> (14, 50). Local standard time."""
    if not s or " " not in s:
        return None
    hm, ampm = s.split()
    if not hm.isdigit():
        return None
    h, m = divmod(int(hm), 100)
    if ampm.upper() == "AM":
        h = 0 if h == 12 else h
    else:
        h = 12 if h == 12 else h + 12
    return h, m


def load_candles(path: Path) -> dict[str, list[dict]]:
    out = defaultdict(list)
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[r["ticker"]].append({"ts": int(r["end_period_ts"]), "ask": r["yes_ask_close"],
                                     "bid": r["yes_bid_close"], "vol": r["volume"],
                                     "oi": r["open_interest"]})
    for v in out.values():
        v.sort(key=lambda c: c["ts"])
    return out


def candle_at(candles: list[dict], at: datetime) -> dict | None:
    t, lo = int(at.timestamp()), int((at - MAX_STALENESS).timestamp())
    best = None
    for c in candles:
        if lo <= c["ts"] <= t:
            best = c
    return best


def _f(s: str) -> float:
    return float(s) if s not in ("", None) else 0.0


def build_trades(markets: list[dict], candles: dict[str, list[dict]], cli: dict[str, dict], tz: ZoneInfo = NY):
    """Return (trades, skipped counts by (snapshot, reason))."""
    trades, skipped = [], defaultdict(int)
    for m in markets:
        md = date.fromisoformat(m["market_date"])
        opened = datetime.fromisoformat(m["open_time"].replace("Z", "+00:00"))
        closed = datetime.fromisoformat(m["close_time"].replace("Z", "+00:00"))
        cs = candles.get(m["ticker"], [])
        for label, off, hour in SNAPSHOTS:
            at = snapshot_utc(md, off, hour, tz)
            if not (opened < at < closed):
                continue
            c = candle_at(cs, at)
            if c is None or c["ask"] == "":
                continue
            yes_ask = Decimal(c["ask"])
            if yes_ask >= YES_ASK_MAX:
                continue
            yes_bid = Decimal(c["bid"] or "0")
            if yes_bid <= 0:
                skipped[(label, "no NO offer (yes_bid 0)")] += 1
                continue
            no_price = 1 - yes_bid
            won = m["result"] == "no"
            fees = {k: taker_fee(no_price, 1, k) for k in FEE_ROUNDING}
            t = int(at.timestamp())
            nxt = sum(_f(x["vol"]) for x in cs if t < x["ts"] <= t + 3 * 3600)
            cl = cli.get(m["market_date"], {})
            hm = parse_cli_time(cl.get("high_time"))
            trades.append({
                "market_date": m["market_date"], "period": period(md), "snapshot": label,
                "ticker": m["ticker"], "yes_sub_title": m["yes_sub_title"],
                "yes_ask": str(yes_ask), "yes_bid": str(yes_bid), "no_price": str(no_price),
                "fee_cent": str(fees["cent"]), "fee_centicent": str(fees["centicent"]),
                "result": m["result"],
                "pnl_cent": str((1 if won else 0) - no_price - fees["cent"]),
                "pnl_centicent": str((1 if won else 0) - no_price - fees["centicent"]),
                "settled_high": m["expiration_value"] or (str(cl["high"]) if cl.get("high") is not None else ""),
                "cli_high_time": cl.get("high_time") or "",
                "early_high": "" if hm is None else ("yes" if hm[0] < 3 else "no"),
                "volume_snapshot_hour": c["vol"], "volume_next_3h": f"{nxt:.2f}",
                "open_interest": c["oi"],
            })
    return trades, skipped


def summarize(trades: list[dict], fee: str = "cent") -> dict:
    pnl = [Decimal(t[f"pnl_{fee}"]) for t in trades]
    cost = [Decimal(t["no_price"]) + Decimal(t[f"fee_{fee}"]) for t in trades]
    by_day = defaultdict(Decimal)
    for t, p in zip(trades, pnl):
        by_day[t["market_date"]] += p
    worst = min(by_day.items(), key=lambda kv: kv[1]) if by_day else ("", Decimal(0))
    n = len(trades)
    wins = sum(1 for t in trades if t["result"] == "no")
    return {"trades": n, "wins": wins, "win_rate": wins / n if n else math.nan,
            "pnl": sum(pnl, Decimal(0)), "capital": sum(cost, Decimal(0)),
            "roc": (sum(pnl, Decimal(0)) / sum(cost, Decimal(0))) if n else Decimal(0),
            "days": len(by_day), "losing_days": sum(1 for v in by_day.values() if v < 0),
            "worst_day": worst[0], "worst_day_pnl": worst[1],
            "fees": sum((Decimal(t[f"fee_{fee}"]) for t in trades), Decimal(0))}


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else math.nan


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--markets", type=Path, required=True)
    p.add_argument("--candles", type=Path, required=True)
    p.add_argument("--cli", type=Path, help="JSON list of NWS CLI rows (valid, high, high_time)")
    p.add_argument("--out", type=Path, default=Path("data/backtest_no_under10.csv"))
    args = p.parse_args(argv)

    with args.markets.open(encoding="utf-8") as f:
        markets = [r for r in csv.DictReader(f) if r["result"] in ("yes", "no")]
    cli = {r["valid"]: r for r in json.loads(args.cli.read_text())} if args.cli else {}
    trades, skipped = build_trades(markets, load_candles(args.candles), cli)
    trades.sort(key=lambda t: (t["market_date"], t["snapshot"], t["ticker"]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_COLUMNS)
        w.writeheader()
        w.writerows(trades)

    groups = [(lab, per) for lab, _, _ in SNAPSHOTS for per in ("ALL", "NWS", "TWC")]
    print(f"{'snapshot':13} {'period':5} {'trades':>6} {'won':>6} {'P&L $ (cent)':>13} {'RoC':>7} "
          f"{'P&L $ (0.01c)':>13} {'RoC':>7} {'worst day':>22}")
    for lab, per in groups:
        ts = [t for t in trades if t["snapshot"] == lab and (per == "ALL" or t["period"] == per)]
        a, b = summarize(ts, "cent"), summarize(ts, "centicent")
        print(f"{lab:13} {per:5} {a['trades']:6} {a['win_rate']*100:5.1f}% {a['pnl']:13.2f} {a['roc']*100:6.2f}% "
              f"{b['pnl']:13.4f} {b['roc']*100:6.2f}% {a['worst_day']:>11} {a['worst_day_pnl']:+.2f}")
    print("\nskipped:", dict(skipped))
    print("\nLiquidity per trade (contracts): median volume in snapshot hour / next 3h / open interest")
    for lab, _, _ in SNAPSHOTS:
        ts = [t for t in trades if t["snapshot"] == lab]
        print(f"  {lab}: {_median([_f(t['volume_snapshot_hour']) for t in ts]):.0f} / "
              f"{_median([_f(t['volume_next_3h']) for t in ts]):.0f} / {_median([_f(t['open_interest']) for t in ts]):.0f}")
    print(f"\n{len(trades)} trades -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
