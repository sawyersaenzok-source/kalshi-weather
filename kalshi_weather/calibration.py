"""Calibration of Kalshi yes_ask prices for NYC daily-high brackets (no model).

For each bracket, take the YES ask at fixed New York local times relative to the
market date D, bucket by price (0-10c, 10-20c, ... 90-100c), and compare each
bucket's average ask with how often those brackets actually settled YES.
Ground truth is Kalshi's settled `result`. Results are split by settlement
period (NWS CLI before 2026-08-14, The Weather Company from then on).

Snapshot price: yes_ask close of the latest hourly candle ending at or before
the snapshot time and no more than MAX_STALENESS earlier. A yes_ask of $1.00
means nobody was offering YES; those are counted as "no ask" and left out.

Usage:
    python -m kalshi_weather.calibration \
        --markets data/kxhighny_..._markets.csv --candles data/kxhighny_..._candles_1h.csv
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
TWC_START = date(2026, 8, 14)
MAX_STALENESS = timedelta(hours=2)

# (label, day offset from market date, local hour). Markets open at 10:00 ET
# the day before, so 11:00 is the first snapshot with a full hour of quotes.
SNAPSHOTS = [
    ("D-1 11:00 ET", -1, 11),
    ("D-1 18:00 ET", -1, 18),
    ("D 08:00 ET", 0, 8),
]

TABLE_COLUMNS = ["period", "snapshot", "bucket", "n", "wins", "avg_price",
                 "win_rate", "ci95_low", "ci95_high"]
SNAPSHOT_COLUMNS = ["ticker", "market_date", "period", "snapshot", "snapshot_utc",
                    "candle_end_utc", "yes_ask", "result"]


def period(market_date: date) -> str:
    return "TWC" if market_date >= TWC_START else "NWS"


def snapshot_utc(market_date: date, day_offset: int, hour: int, tz: ZoneInfo = NY) -> datetime:
    d = market_date + timedelta(days=day_offset)
    return datetime(d.year, d.month, d.day, hour, tzinfo=tz).astimezone(timezone.utc)


def bucket(price: Decimal) -> int:
    """0 for [0, 0.10), 1 for [0.10, 0.20), ... 9 for [0.90, 1.00)."""
    return min(int(price * 10), 9)


def bucket_label(b: int) -> str:
    return f"{b * 10}-{b * 10 + 10}c"


def wilson(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    p = wins / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def price_at(candles: list[tuple[int, str]], at: datetime) -> tuple[int, str] | None:
    """Latest (end_ts, yes_ask_close) ending at/before `at`, within MAX_STALENESS."""
    t = int(at.timestamp())
    lo = int((at - MAX_STALENESS).timestamp())
    best = None
    for end_ts, ask in candles:
        if lo <= end_ts <= t and (best is None or end_ts > best[0]):
            best = (end_ts, ask)
    return best


def take_snapshots(markets: list[dict], candles_by_ticker: dict[str, list[tuple[int, str]]], tz: ZoneInfo = NY):
    """Yield one snapshot row per market and snapshot, with a status."""
    for m in markets:
        md = date.fromisoformat(m["market_date"])
        opened, closed = _ts(m["open_time"]), _ts(m["close_time"])
        for label, off, hour in SNAPSHOTS:
            at = snapshot_utc(md, off, hour, tz)
            row = {"ticker": m["ticker"], "market_date": m["market_date"], "period": period(md),
                   "snapshot": label, "snapshot_utc": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "candle_end_utc": "", "yes_ask": "", "result": m["result"]}
            if not (opened < at < closed):
                status = "not trading"
            else:
                hit = price_at(candles_by_ticker.get(m["ticker"], []), at)
                if hit is None or hit[1] == "":
                    status = "no candle"
                else:
                    row["candle_end_utc"] = datetime.fromtimestamp(hit[0], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    row["yes_ask"] = hit[1]
                    status = "no ask" if Decimal(hit[1]) >= 1 else "ok"
            yield row, status


def calibration_table(snaps: list[dict]) -> list[dict]:
    agg = defaultdict(lambda: [0, 0, Decimal(0)])
    for s in snaps:
        p = Decimal(s["yes_ask"])
        a = agg[(s["period"], s["snapshot"], bucket(p))]
        a[0] += 1
        a[1] += s["result"] == "yes"
        a[2] += p
    order = {lab: i for i, (lab, _, _) in enumerate(SNAPSHOTS)}
    out = []
    for (per, snap, b), (n, wins, total) in sorted(agg.items(), key=lambda kv: (kv[0][0], order[kv[0][1]], kv[0][2])):
        lo, hi = wilson(wins, n)
        out.append({"period": per, "snapshot": snap, "bucket": bucket_label(b), "n": n, "wins": wins,
                    "avg_price": round(float(total / n), 4), "win_rate": round(wins / n, 4),
                    "ci95_low": round(lo, 4), "ci95_high": round(hi, 4)})
    return out


def load(markets_csv: Path, candles_csv: Path):
    with markets_csv.open(encoding="utf-8") as f:
        markets = [r for r in csv.DictReader(f) if r["result"] in ("yes", "no")]
    candles = defaultdict(list)
    with candles_csv.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            candles[r["ticker"]].append((int(r["end_period_ts"]), r["yes_ask_close"]))
    return markets, candles


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--markets", type=Path, required=True)
    p.add_argument("--candles", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, default=Path("data"))
    args = p.parse_args(argv)

    markets, candles = load(args.markets, args.candles)
    all_snaps, statuses = [], defaultdict(lambda: defaultdict(int))
    for row, status in take_snapshots(markets, candles):
        statuses[(row["period"], row["snapshot"])][status] += 1
        if status == "ok":
            all_snaps.append(row)
    table = calibration_table(all_snaps)
    _write(args.out_dir / "calibration_yes_ask_snapshots.csv", SNAPSHOT_COLUMNS, all_snaps)
    _write(args.out_dir / "calibration_yes_ask.csv", TABLE_COLUMNS, table)

    print("Snapshot coverage (bracket-snapshots):")
    for (per, snap), st in sorted(statuses.items()):
        print(f"  {per} {snap}: " + ", ".join(f"{k} {v}" for k, v in sorted(st.items())))
    print()
    cur = None
    for r in table:
        if (r["period"], r["snapshot"]) != cur:
            cur = (r["period"], r["snapshot"])
            print(f"\n{cur[0]} | {cur[1]}\n  bucket     n   avg ask   won    95% CI")
        print(f"  {r['bucket']:8} {r['n']:4}   {r['avg_price']*100:5.1f}c  {r['win_rate']*100:5.1f}%  "
              f"[{r['ci95_low']*100:4.1f}, {r['ci95_high']*100:5.1f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
