"""Calibration of Kalshi YES asks for AAA national gas-price markets (no model).

Same check as calibration.py for weather: take each contract's YES ask at fixed
New York times relative to the settlement date D, bucket by price (0-10c ...
90-100c), and compare each bucket's average ask with how often it settled YES.
Ground truth is Kalshi's `result`.

Snapshot times (fixed before looking at results). Every series stops trading
at 23:59 ET on D-1 and settles on AAA's print for D:
  KXAAAGASD (opens ~08:00 ET D-1):  D-1 10:00, D-1 16:00, D-1 22:00
  KXAAAGASW (opens Monday D-7):     D-6 12:00, D-4 12:00, D-1 12:00
  KXAAAGASM (opens ~a month ahead): D-21 12:00, D-14 12:00, D-7 12:00, D-1 12:00

Price: yes_ask close of the latest hourly candle ending at/before the snapshot,
no more than 2 hours old (calibration.price_at). An ask of $1.00 means no YES
offer and is left out.

Contracts in a ladder share one outcome (the AAA print), so they aren't
independent. Besides Wilson intervals (which assume independence, as in the
weather table), each bucket's gap (settled YES rate minus average ask) gets a
95% interval from a bootstrap that resamples whole settlement dates.

Quote check (added after seeing the ask table, so exploratory): an ask far
above the bid isn't an estimate of anything. quote_table() keeps two-sided
quotes, groups them by bid/ask midpoint, and compares the settled YES rate with
the bid as well as the ask. Only a rate below the bid (NO side) or above the ask
(YES side) could pay a taker, before fees.

    python -m kalshi_weather.gas_calibration
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from kalshi_weather.calibration import bucket, bucket_label, price_at, snapshot_utc, wilson
from kalshi_weather.gas_history import load_market_rows

SNAPSHOTS = {
    "KXAAAGASD": [("D-1 10:00 ET", -1, 10), ("D-1 16:00 ET", -1, 16), ("D-1 22:00 ET", -1, 22)],
    "KXAAAGASW": [("D-6 12:00 ET", -6, 12), ("D-4 12:00 ET", -4, 12), ("D-1 12:00 ET", -1, 12)],
    "KXAAAGASM": [("D-21 12:00 ET", -21, 12), ("D-14 12:00 ET", -14, 12),
                  ("D-7 12:00 ET", -7, 12), ("D-1 12:00 ET", -1, 12)],
}
ALL = "All snapshots"
BOOT = 2000
SEED = 20261218

TABLE_COLUMNS = ["series", "snapshot", "bucket", "n", "dates", "wins", "avg_ask", "win_rate",
                 "ci95_low", "ci95_high", "gap", "gap_ci95_low", "gap_ci95_high"]
SNAPSHOT_COLUMNS = ["series", "ticker", "market_date", "threshold", "snapshot", "snapshot_utc",
                    "candle_end_utc", "yes_ask", "yes_bid", "result"]


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def take_snapshots(markets: list[dict], asks: dict, bids: dict):
    """Yield (row, status) for every market x snapshot of its series."""
    for m in markets:
        snaps = SNAPSHOTS.get(m["series"])
        if not snaps or not m["market_date"]:
            continue
        md = date.fromisoformat(m["market_date"])
        opened, closed = _ts(m["open_time"]), _ts(m["close_time"])
        for label, off, hour in snaps:
            at = snapshot_utc(md, off, hour)
            row = {"series": m["series"], "ticker": m["ticker"], "market_date": m["market_date"],
                   "threshold": m["threshold"], "snapshot": label,
                   "snapshot_utc": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "candle_end_utc": "",
                   "yes_ask": "", "yes_bid": "", "result": m["result"]}
            if not (opened < at < closed):
                yield row, "not trading"
                continue
            hit = price_at(asks.get(m["ticker"], []), at)
            if hit is None or hit[1] == "":
                yield row, "no candle"
                continue
            row["candle_end_utc"] = datetime.fromtimestamp(hit[0], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            row["yes_ask"] = hit[1]
            b = price_at(bids.get(m["ticker"], []), at)
            row["yes_bid"] = b[1] if b else ""
            yield row, ("no ask" if Decimal(hit[1]) >= 1 else "ok")


def _cells(snaps):
    """{(series, snapshot, bucket): {date: [n, wins, sum_ask]}}, plus an 'All snapshots' copy."""
    cells = defaultdict(lambda: defaultdict(lambda: [0, 0, 0.0]))
    for s in snaps:
        p = float(s["yes_ask"])
        b = bucket(Decimal(s["yes_ask"]))
        for snap in (s["snapshot"], ALL):
            c = cells[(s["series"], snap, b)][s["market_date"]]
            c[0] += 1
            c[1] += s["result"] == "yes"
            c[2] += p
    return cells


def calibration_table(snaps: list[dict], boot: int = BOOT, seed: int = SEED) -> list[dict]:
    cells = _cells(snaps)
    # Dates eligible for resampling: every date with any snapshot in that series/snapshot.
    dates = defaultdict(set)
    for s in snaps:
        dates[(s["series"], s["snapshot"])].add(s["market_date"])
        dates[(s["series"], ALL)].add(s["market_date"])
    rng = random.Random(seed)
    order = {}
    for ser, lst in SNAPSHOTS.items():
        for i, (lab, _, _) in enumerate(lst):
            order[(ser, lab)] = i
        order[(ser, ALL)] = len(lst)
    out = []
    for key in sorted(cells, key=lambda k: (k[0], order.get((k[0], k[1]), 99), k[2])):
        ser, snap, b = key
        per_date = cells[key]
        n = sum(v[0] for v in per_date.values())
        wins = sum(v[1] for v in per_date.values())
        tot = sum(v[2] for v in per_date.values())
        lo, hi = wilson(wins, n)
        pool = sorted(dates[(ser, snap)])
        gaps = []
        for _ in range(boot):
            bn = bw = 0
            bt = 0.0
            for d in rng.choices(pool, k=len(pool)):
                v = per_date.get(d)
                if v:
                    bn += v[0]; bw += v[1]; bt += v[2]
            if bn:
                gaps.append(bw / bn - bt / bn)
        gaps.sort()
        glo = gaps[int(0.025 * len(gaps))] if gaps else float("nan")
        ghi = gaps[int(0.975 * len(gaps)) - 1] if gaps else float("nan")
        out.append({"series": ser, "snapshot": snap, "bucket": bucket_label(b), "n": n,
                    "dates": len(per_date), "wins": wins, "avg_ask": round(tot / n, 4),
                    "win_rate": round(wins / n, 4), "ci95_low": round(lo, 4), "ci95_high": round(hi, 4),
                    "gap": round(wins / n - tot / n, 4), "gap_ci95_low": round(glo, 4),
                    "gap_ci95_high": round(ghi, 4)})
    return out


BANDS = [("mid 0-10c", 0.0, 0.1), ("mid 10-30c", 0.1, 0.3), ("mid 30-50c", 0.3, 0.5),
         ("mid 50-70c", 0.5, 0.7), ("mid 70-90c", 0.7, 0.9), ("mid 90-100c", 0.9, 1.01)]
TIGHT = "mid 10-90c, spread<=5c"
SPLIT = "2026-08-08"  # midpoint of the daily series' dates
QUOTE_COLUMNS = ["series", "snapshot", "dates_used", "group", "n", "dates", "avg_bid", "avg_ask",
                 "win_rate", "win_minus_bid", "wmb_ci95_low", "wmb_ci95_high",
                 "win_minus_ask", "wma_ci95_low", "wma_ci95_high"]


def _date_boot(rows: list[tuple[str, float]], boot: int, seed: int) -> tuple[float, float]:
    by = defaultdict(lambda: [0, 0.0])
    for d, x in rows:
        by[d][0] += 1
        by[d][1] += x
    vals = [by[d] for d in sorted(by)]
    rng = random.Random(seed)
    out = []
    for _ in range(boot):
        pick = rng.choices(vals, k=len(vals))
        out.append(sum(v[1] for v in pick) / sum(v[0] for v in pick))
    out.sort()
    return out[int(0.025 * boot)], out[int(0.975 * boot) - 1]


def quote_table(snaps: list[dict], boot: int = BOOT, seed: int = SEED) -> list[dict]:
    cells = defaultdict(list)
    for s in snaps:
        bid, ask = float(s["yes_bid"] or 0), float(s["yes_ask"])
        if bid <= 0:
            continue
        mid = round((bid + ask) / 2, 6)
        groups = [lab for lab, lo, hi in BANDS if lo <= mid < hi]
        if 0.1 <= mid < 0.9 and round(ask - bid, 6) <= 0.05:
            groups.append(TIGHT)
        half = "before " + SPLIT if s["market_date"] < SPLIT else "from " + SPLIT
        for g in groups:
            for used in ("all", half):
                cells[(s["series"], s["snapshot"], used, g)].append(
                    (s["market_date"], bid, ask, float(s["result"] == "yes")))
    order = {(ser, lab): i for ser, lst in SNAPSHOTS.items() for i, (lab, _, _) in enumerate(lst)}
    gorder = [b[0] for b in BANDS] + [TIGHT]
    out = []
    for key in sorted(cells, key=lambda k: (k[0], order[(k[0], k[1])], k[2], gorder.index(k[3]))):
        rows = cells[key]
        n = len(rows)
        bid, ask, win = (sum(r[i] for r in rows) / n for i in (1, 2, 3))
        bl, bh = _date_boot([(r[0], r[3] - r[1]) for r in rows], boot, seed)
        al, ah = _date_boot([(r[0], r[3] - r[2]) for r in rows], boot, seed)
        vals = [bid, ask, win, win - bid, bl, bh, win - ask, al, ah]
        out.append(dict(zip(QUOTE_COLUMNS, [*key, n, len({r[0] for r in rows}), *(round(v, 4) for v in vals)])))
    return out


def load(manifest: Path):
    man = json.loads(manifest.read_text())
    markets, asks, bids = [], defaultdict(list), defaultdict(list)
    for ser, info in man.items():
        markets.extend(r for r in load_market_rows([info["markets_csv"]])
                       if r["result"] in ("yes", "no") and r["threshold"] and r["region"] == "United States")
        with Path(info["candles_csv"]).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                t = int(r["end_period_ts"])
                asks[r["ticker"]].append((t, r["yes_ask_close"]))
                bids[r["ticker"]].append((t, r["yes_bid_close"]))
    return markets, asks, bids


def _write(path: Path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--manifest", type=Path, default=Path("data/gas/manifest.json"))
    ap.add_argument("--out-dir", type=Path, default=Path("data/gas"))
    args = ap.parse_args(argv)

    markets, asks, bids = load(args.manifest)
    snaps, status = [], defaultdict(lambda: defaultdict(int))
    for row, st in take_snapshots(markets, asks, bids):
        status[(row["series"], row["snapshot"])][st] += 1
        if st == "ok":
            snaps.append(row)
    table = calibration_table(snaps)
    _write(args.out_dir / "gas_calibration_snapshots.csv", SNAPSHOT_COLUMNS, snaps)
    _write(args.out_dir / "gas_calibration.csv", TABLE_COLUMNS, table)

    quotes = quote_table(snaps)
    _write(args.out_dir / "gas_quote_check.csv", QUOTE_COLUMNS, quotes)

    print("Snapshot coverage (contract-snapshots):")
    for (ser, snap), st in sorted(status.items()):
        print(f"  {ser} {snap}: " + ", ".join(f"{k} {v}" for k, v in sorted(st.items())))
    cur = None
    for r in table:
        if (r["series"], r["snapshot"]) != cur:
            cur = (r["series"], r["snapshot"])
            print(f"\n{cur[0]} | {cur[1]}\n  bucket       n  dates  avg ask   won   Wilson 95%     gap [date-bootstrap 95%]")
        print(f"  {r['bucket']:9} {r['n']:5} {r['dates']:5}   {r['avg_ask']*100:5.1f}c {r['win_rate']*100:5.1f}%  "
              f"[{r['ci95_low']*100:5.1f},{r['ci95_high']*100:5.1f}]  {r['gap']*100:+5.1f} "
              f"[{r['gap_ci95_low']*100:+5.1f}, {r['gap_ci95_high']*100:+5.1f}]")
    print("\nQuote check, two-sided quotes by midpoint (cents / points):")
    for r in quotes:
        c = {k: 100 * v for k, v in r.items() if isinstance(v, float)}
        print(f"  {r['series']} {r['snapshot']:13} {r['dates_used']:17} {r['group']:23} n {r['n']:4} "
              f"days {r['dates']:3} bid {c['avg_bid']:5.1f} ask {c['avg_ask']:5.1f} won {c['win_rate']:5.1f}  "
              f"won-bid {c['win_minus_bid']:+5.1f} [{c['wmb_ci95_low']:+5.1f},{c['wmb_ci95_high']:+5.1f}]  "
              f"won-ask {c['win_minus_ask']:+5.1f} [{c['wma_ci95_low']:+5.1f},{c['wma_ci95_high']:+5.1f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
