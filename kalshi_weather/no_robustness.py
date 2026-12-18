"""Robustness checks on the NO-under-10c paper backtest (no orders).

1. Day-block bootstrap of total P&L per snapshot, both fee rules.
2. Per-order fee at 10 and 25 contracts (round up to the cent), SAME fill
   price as the 1-contract test: assumes the whole order fills at the NO
   price seen, which overstates what larger orders would get.
3. Edge-of-day highs (NWS CLI high time before 3 AM or from 9 PM, local
   standard time): Fisher exact test of losing days vs all traded days, and
   price vs hit rate of the bracket covering the overnight temperature.

Inputs are the CSVs written by backtest_no, calibration and history, plus
the NWS CLI JSON and hourly Central Park obs (IEM ASOS, station NYC).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from kalshi_weather.backtest_no import TAKER_RATE, parse_cli_time
from kalshi_weather.calibration import SNAPSHOTS

SNAPS = [s[0] for s in SNAPSHOTS]
EARLY_BEFORE_H = 3   # high before 03:00 LST
LATE_FROM_H = 21     # high at/after 21:00 LST


# ---------------------------------------------------------------- helpers

def edge_kind(high_time: str | None) -> str:
    hm = parse_cli_time(high_time)
    if hm is None:
        return ""
    if hm[0] < EARLY_BEFORE_H:
        return "early"
    if hm[0] >= LATE_FROM_H:
        return "late"
    return "no"


def fee_per_order_cent(price: Decimal, contracts: int) -> Decimal:
    raw = TAKER_RATE * contracts * price * (1 - price)
    return (raw / Decimal("0.01")).to_integral_value(rounding=ROUND_CEILING) * Decimal("0.01")


def bootstrap_total(day_totals: list[float], n_boot: int = 10000, seed: int = 7) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(day_totals)
    sums = sorted(sum(rng.choice(day_totals) for _ in range(n)) for _ in range(n_boot))
    return sums[int(0.025 * n_boot)], sums[int(0.975 * n_boot) - 1]


def fisher_greater(k: int, n_edge: int, n_lose: int, n_total: int) -> float:
    """One-sided P(X >= k), X ~ hypergeometric: n_lose draws from n_total days, n_edge of them edge days."""
    denom = math.comb(n_total, n_lose)
    return sum(math.comb(n_edge, x) * math.comb(n_total - n_edge, n_lose - x)
               for x in range(k, min(n_edge, n_lose) + 1)) / denom


def wilson(w: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    p = w / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------ main

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--trades", type=Path, default=Path("data/backtest_no_under10.csv"))
    p.add_argument("--markets", type=Path, required=True)
    p.add_argument("--snapshots", type=Path, default=Path("data/calibration_yes_ask_snapshots.csv"))
    p.add_argument("--cli", type=Path, default=Path("data/knyc_cli_2025_2026.json"))
    p.add_argument("--asos", type=Path, default=Path("data/knyc_asos_hourly.csv"))
    args = p.parse_args(argv)

    trades = _read(args.trades)
    cli = {r["valid"]: r for r in json.loads(args.cli.read_text())}

    # 0. all-three row
    print("=== All three snapshots together (cent rule / $0.0001 rule)")
    n = len(trades); w = sum(t["result"] == "no" for t in trades)
    for fee in ("cent", "centicent"):
        pnl = sum(Decimal(t[f"pnl_{fee}"]) for t in trades)
        cap = sum(Decimal(t["no_price"]) + Decimal(t[f"fee_{fee}"]) for t in trades)
        print(f"  {fee:9}: trades {n}, won {w} ({w/n:.1%}), P&L {pnl:+.4f}, capital {cap:.2f}, RoC {pnl/cap:+.2%}")

    # 1. bootstrap by day
    print("\n=== 1. Day-block bootstrap, 10,000 resamples: 95% CI for total P&L")
    for snap in SNAPS + ["ALL"]:
        ts = [t for t in trades if snap == "ALL" or t["snapshot"] == snap]
        out = []
        for fee in ("cent", "centicent"):
            by = defaultdict(float)
            for t in ts:
                by[t["market_date"]] += float(t[f"pnl_{fee}"])
            lo, hi = bootstrap_total(list(by.values()))
            out.append(f"{fee}: {sum(by.values()):+7.2f} [{lo:+7.2f}, {hi:+7.2f}]")
        print(f"  {snap:13} days {len({t['market_date'] for t in ts}):3} | " + " | ".join(out))

    # 2. fee at size
    print("\n=== 2. Per-order cent-rounded fee at size (SAME fill price assumed for every contract)")
    print("  P&L per contract-equivalent (total / contracts per order)")
    for snap in SNAPS + ["ALL"]:
        ts = [t for t in trades if snap == "ALL" or t["snapshot"] == snap]
        row = []
        base = None
        for c in (1, 10, 25):
            tot = Decimal(0); cap = Decimal(0)
            for t in ts:
                pr = Decimal(t["no_price"]); f = fee_per_order_cent(pr, c)
                tot += c * ((1 if t["result"] == "no" else 0) - pr) - f
                cap += c * pr + f
            per = tot / c
            base = per if c == 1 else base
            row.append(f"{c:>2}: {per:+7.2f} (RoC {tot/cap:+.2%})")
        print(f"  {snap:13} " + " | ".join(row))
    # the floor: fee with no rounding at all
    for snap in SNAPS + ["ALL"]:
        ts = [t for t in trades if snap == "ALL" or t["snapshot"] == snap]
        tot = sum(float((1 if t["result"] == "no" else 0) - Decimal(t["no_price"]) - TAKER_RATE * Decimal(t["no_price"]) * (1 - Decimal(t["no_price"]))) for t in ts)
        print(f"  {snap:13} unrounded fee (limit of large size): {tot:+.2f}")

    # 3a. edge-of-day highs: Fisher exact
    print("\n=== 3a. Edge-of-day highs (CLI high before 03:00 or from 21:00 LST)")
    days = sorted({t["market_date"] for t in trades})
    kind = {d: edge_kind(cli.get(d, {}).get("high_time")) for d in days}
    lose_days = {t["market_date"] for t in trades if t["result"] == "yes"}
    n_total = len(days); n_edge = sum(k in ("early", "late") for k in kind.values())
    n_lose = len(lose_days); k = sum(kind[d] in ("early", "late") for d in lose_days)
    pval = fisher_greater(k, n_edge, n_lose, n_total)
    print(f"  traded days {n_total}: edge {n_edge} (early {sum(v=='early' for v in kind.values())}, late {sum(v=='late' for v in kind.values())}), missing time {sum(v=='' for v in kind.values())}")
    print(f"  losing days {n_lose}: edge {k} ({k/n_lose:.0%}) vs non-losing days {n_total-n_lose}: edge {n_edge-k} ({(n_edge-k)/(n_total-n_lose):.0%})")
    print(f"  Fisher exact, one-sided (losing days have more edge highs): p = {pval:.3f}")

    # 3b. overnight bracket on edge days: price vs hit rate
    obs = []
    with args.asos.open() as f:
        for r in csv.DictReader(f):
            if r["tmpf"]:
                obs.append((datetime.strptime(r["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc), float(r["tmpf"])))
    def omax(a, b):
        v = [t for ts_, t in obs if a <= ts_ < b]
        return round(max(v)) if v else None
    markets = [m for m in _read(args.markets) if m["result"] in ("yes", "no")]
    by_date = defaultdict(list)
    for m in markets:
        by_date[m["market_date"]].append(m)
    snaps = defaultdict(dict)
    for s in _read(args.snapshots):
        snaps[s["ticker"]][s["snapshot"]] = Decimal(s["yes_ask"])
    def bracket_for(ms, temp):
        for m in ms:
            lo = int(m["yes_low_f"]) if m["yes_low_f"] else -999
            hi = int(m["yes_high_f"]) if m["yes_high_f"] else 999
            if lo <= temp <= hi:
                return m
        return None

    print("\n=== 3b. Bracket covering the overnight temperature: YES ask vs how often it won")
    print("  overnight temp = max hourly obs 00-03 LST (early) or 21-24 LST (late) on the market day")
    groups = {"edge days": [d for d in days if kind[d] in ("early", "late")],
              "all days (early window)": days}
    for gname, gdays in groups.items():
        for snap in SNAPS:
            asks, hits = [], 0
            for d in gdays:
                dd = date.fromisoformat(d)
                base = datetime(dd.year, dd.month, dd.day, 5, tzinfo=timezone.utc)  # 00:00 LST
                win = (base, base + timedelta(hours=3)) if (gname != "edge days" or kind[d] == "early") \
                    else (base + timedelta(hours=21), base + timedelta(hours=24))
                t = omax(*win)
                b = bracket_for(by_date[d], t) if t is not None else None
                if b is None or snap not in snaps[b["ticker"]]:
                    continue
                asks.append(float(snaps[b["ticker"]][snap])); hits += b["result"] == "yes"
            if asks:
                lo, hi = wilson(hits, len(asks))
                print(f"  {gname:24} {snap:13} n={len(asks):3}  avg ask {sum(asks)/len(asks)*100:5.1f}c  won {hits/len(asks):6.1%}  95% CI [{lo:.0%}, {hi:.0%}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
