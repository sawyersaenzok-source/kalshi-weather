"""Check A: did makers who sold YES to YES-buying takers before earnings calls make money? Kalshi data only.

Download (read-only, public endpoints): every trade in the markets earnings_analysis
uses, from GET /markets/trades and /historical/trades (merged by trade_id).
Saved to data/earnings/trades/<series>.json.gz, resumable.

Settings fixed 2026-12-20, before any trade was downloaded:

  Trades     non-block trades created before the call start (Kalshi milestone).
  Maker side taker_side == "yes": a taker bought YES, so the resting order sold YES
             (equivalently bought NO) at yes_price. Maker P&L per contract
             = yes_price - settled YES - maker fee.
  Maker fee  Primary: none. All 232 series have fee_type "quadratic"; the API schema maps
             that to the general (taker) fee table with no maker section, and no series
             has a recorded fee change. Sensitivity: 0.0175 * P * (1 - P) per contract
             (the 0.25 maker multiplier of "quadratic_with_maker_fees").
  Weighting  per contract (count_fp). Intervals: 95%, 2,000 resamples of whole calls.
  Splits     early / late half: calls before / from the median call date among calls with
             at least one such trade. Word type: first / repeat / new as in
             earnings_analysis. Window: all pre-call trades; secondary, last 24 h only.
             Price: 10c buckets of yes_price.
  Secondary  the mirror: makers who sold NO to NO-buying takers (P&L = settled YES - yes_price).
  Depth      contracts traded per price bucket and the trade-size distribution. This is
             what existing makers earned; it isn't what a newcomer joining the back of
             the queue would earn.

    python -m kalshi_weather.earnings_trades --download
    python -m kalshi_weather.earnings_trades
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

import requests

from kalshi_weather.earnings_analysis import DIR, build, load
from kalshi_weather.history import KalshiClient, parse_ts

log = logging.getLogger("kalshi_weather.earnings_trades")
BOOT, SEED = 2000, 20261220
MAKER_RATE = 0.0175


def fetch_trades(client: KalshiClient, ticker: str) -> list[dict]:
    found: dict[str, dict] = {}
    for path in ("/markets/trades", "/historical/trades"):
        try:
            for t in client.paginate(path, {"ticker": ticker, "limit": 1000}, key="trades"):
                found[t["trade_id"]] = t
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code not in (400, 404):
                raise
    return sorted(found.values(), key=lambda t: t["created_time"])


def download(rows: list[dict], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    by_series = defaultdict(list)
    for r in rows:
        by_series[r["series"]].append(r["ticker"])
    client = KalshiClient(min_interval=0.25)
    for i, (s, tickers) in enumerate(sorted(by_series.items()), 1):
        p = out / f"{s}.json.gz"
        if p.exists():
            continue
        data = {t: [[x["created_time"], x["taker_side"], float(x["yes_price_dollars"]), float(x["count_fp"]),
                     bool(x.get("is_block_trade"))] for x in fetch_trades(client, t)] for t in tickers}
        tmp = p.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(data, f)
        tmp.replace(p)
        log.info("[%d/%d] %s: %d markets, %d trades", i, len(by_series), s, len(tickers),
                 sum(len(v) for v in data.values()))


def maker_fills(rows: list[dict], trades: dict[str, list], side: str = "yes", window: float | None = None) -> list[dict]:
    """Pre-call fills where the taker bought `side`; P&L is from the maker's point of view."""
    out = []
    for r in rows:
        for ts, taker, price, n, block in trades.get(r["ticker"], []):
            t = parse_ts(ts).timestamp()
            if block or taker != side or t >= r["start"] or (window and t < r["start"] - window):
                continue
            pnl = price - r["win"] if side == "yes" else r["win"] - price
            out.append({"event": r["event"], "date": r["date"], "type": r["type"], "price": price, "n": n,
                        "pnl": pnl, "fee": MAKER_RATE * price * (1 - price)})
    return out


def wci(fills: list[dict], key: str = "pnl", fee: bool = False) -> dict:
    """Contract-weighted mean with a call-clustered bootstrap interval."""
    if not fills:
        return {"contracts": 0}
    by = defaultdict(lambda: [0.0, 0.0])
    for f in fills:
        x = f[key] - (f["fee"] if fee else 0)
        by[f["event"]][0] += f["n"] * x
        by[f["event"]][1] += f["n"]
    vals = list(by.values())
    rng = random.Random(SEED)
    sims = sorted(sum(v[0] for v in s) / sum(v[1] for v in s) for s in
                  (rng.choices(vals, k=len(vals)) for _ in range(BOOT)))
    tot = sum(v[1] for v in vals)
    return {"contracts": round(tot), "calls": len(vals), "mean": sum(v[0] for v in vals) / tot,
            "lo": sims[int(.025 * BOOT)], "hi": sims[int(.975 * BOOT) - 1],
            "avg_price": sum(f["price"] * f["n"] for f in fills) / tot}


def report(fills: list[dict], label: str) -> list[dict]:
    out = []

    def add(group, fs):
        if fs:
            a, b = wci(fs), wci(fs, fee=True)
            out.append({"set": label, "group": group, "contracts": a["contracts"], "calls": a["calls"],
                        "fills": len(fs), "avg_price": a["avg_price"], "pnl": a["mean"], "lo": a["lo"], "hi": a["hi"],
                        "pnl_fee": b["mean"], "lo_fee": b["lo"], "hi_fee": b["hi"]})

    add("all", fills)
    mid = sorted(f["date"] for f in {f["event"]: f for f in fills}.values())[len({f["event"] for f in fills}) // 2]
    add(f"before {mid}", [f for f in fills if f["date"] < mid])
    add(f"from {mid}", [f for f in fills if f["date"] >= mid])
    for ty in ("first", "repeat", "new"):
        add(ty, [f for f in fills if f["type"] == ty])
        add(f"{ty}, before {mid}", [f for f in fills if f["type"] == ty and f["date"] < mid])
        add(f"{ty}, from {mid}", [f for f in fills if f["type"] == ty and f["date"] >= mid])
    for b in range(10):
        add(f"price {b * 10}-{b * 10 + 10}c", [f for f in fills if min(int(f["price"] * 10), 9) == b])
    return out


def depth(fills: list[dict]) -> dict:
    sizes = sorted(f["n"] for f in fills)
    per_bucket = defaultdict(float)
    for f in fills:
        per_bucket[min(int(f["price"] * 10), 9)] += f["n"]
    q = lambda p: sizes[min(len(sizes) - 1, int(p * len(sizes)))]
    return {"fills": len(sizes), "contracts": round(sum(sizes)), "size_median": q(.5), "size_p90": q(.9),
            "size_p99": q(.99), "contracts_by_price": {f"{b * 10}-{b * 10 + 10}c": round(v)
                                                       for b, v in sorted(per_bucket.items())}}


def load_trades(d: Path) -> dict[str, list]:
    out = {}
    for p in sorted((d / "trades").glob("*.json.gz")):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            out.update(json.load(f))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--dir", type=Path, default=DIR)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    markets, ms = load(args.dir)
    rows, _ = build(markets, ms)
    if args.download:
        download(rows, args.dir / "trades")
    trades = load_trades(args.dir)
    rows = [r for r in rows if r["ticker"] in trades]
    print(f"{len(rows)} markets with trades loaded")
    table = []
    sets = {"YES-sellers, all pre-call": maker_fills(rows, trades, "yes"),
            "YES-sellers, last 24 h": maker_fills(rows, trades, "yes", 24 * 3600),
            "NO-sellers (mirror), all pre-call": maker_fills(rows, trades, "no")}
    for label, fs in sets.items():
        table += report(fs, label)
        print(f"\n{label}: depth {json.dumps(depth(fs))}")
    from kalshi_weather.earnings_analysis import write
    write(args.dir / "maker_check.csv", table)
    for t in table:
        print(f"{t['set'][:30]:30} {t['group'][:26]:26} contracts {t['contracts']:9} calls {t['calls']:4} "
              f"price {100*t['avg_price']:5.1f}  P&L {100*t['pnl']:+5.2f}c [{100*t['lo']:+.2f},{100*t['hi']:+.2f}]  "
              f"with fee {100*t['pnl_fee']:+5.2f}c [{100*t['lo_fee']:+.2f},{100*t['hi_fee']:+.2f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
