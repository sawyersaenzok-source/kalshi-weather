"""Compare Kalshi daily-high cities: calibration, spread, volume, NO backtest.

Paper analysis only. Reads the markets/candles CSVs that history.py wrote for
each series (listed in a manifest JSON) and, per city:

- Under 10c: YES ask vs how often it won, pooled over the three snapshots
  (11:00 and 18:00 the day before, 08:00 on the day, in the CITY'S local time).
- Median bid-ask spread (cents) at those snapshots, two-sided quotes only.
- Median daily volume: contracts traded per market day, summed over brackets.
- NO backtest (buy 1 NO at 1 - yes_bid when YES ask < 10c), $0.0001 fee rule,
  with a day-block bootstrap 95% interval for total P&L.

Out-of-sample check (rules fixed before looking at results):
- Rank on market days before the cutoff (default: last market date - 61 days,
  i.e. the first ~4 of 6 months), by the mean of four ranks: under-10c gap
  (won - ask; more negative is better for NO), median spread (lower), median
  daily volume (higher), NO return on capital (higher; RoC, not total P&L,
  because some series started mid-window).
- A city "holds up" on the held-back days only if all hold there:
  1. under-10c gap < 0;  2. NO P&L > 0;
  3. median spread <= 2x and median daily volume >= 0.5x its ranking-period value.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from kalshi_weather.backtest_no import build_trades, load_candles, summarize
from kalshi_weather.calibration import take_snapshots, wilson
from kalshi_weather.no_robustness import bootstrap_total

ET, CT, MT, PT = (ZoneInfo(z) for z in ("America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"))
# series -> (city, local time zone)
CITIES = {
    "KXHIGHNY": ("New York", ET), "KXHIGHPHIL": ("Philadelphia", ET), "KXHIGHTATL": ("Atlanta", ET),
    "KXHIGHTBOS": ("Boston", ET), "KXHIGHTDC": ("Washington DC", ET), "KXHIGHTEWR": ("Newark", ET),
    "KXHIGHTTTN": ("Trenton", ET), "KXHIGHMIA": ("Miami", ET), "KXHIGHTSDF": ("Louisville", ET),
    "KXHIGHCHI": ("Chicago", CT), "KXHIGHAUS": ("Austin", CT), "KXHIGHTDAL": ("Dallas", CT),
    "KXHIGHTHOU": ("Houston", CT), "KXHIGHTMIN": ("Minneapolis", CT), "KXHIGHTNOLA": ("New Orleans", CT),
    "KXHIGHTOKC": ("Oklahoma City", CT), "KXHIGHTSATX": ("San Antonio", CT),
    "KXHIGHDEN": ("Denver", MT), "KXHIGHTPHX": ("Phoenix", ZoneInfo("America/Phoenix")),
    "KXHIGHLAX": ("Los Angeles", PT), "KXHIGHTLV": ("Las Vegas", PT), "KXHIGHTSAN": ("San Diego", PT),
    "KXHIGHTSEA": ("Seattle", PT), "KXHIGHTSFO": ("San Francisco", PT),
}

COLUMNS = ["series", "city", "days", "sources", "u10_n", "u10_avg_ask_c", "u10_won_pct", "u10_gap_pp",
           "u10_ci_low_pct", "u10_ci_high_pct", "median_spread_c", "median_daily_volume",
           "no_trades", "no_pnl", "no_roc_pct", "no_ci_low", "no_ci_high"]


def analyze(series: str, markets_csv: Path, candles_csv: Path,
            start: str | None = None, end: str | None = None) -> dict:
    """Metrics for market dates in [start, end) (ISO dates; None = open)."""
    city, tz = CITIES[series]
    with markets_csv.open(encoding="utf-8") as f:
        markets = [r for r in csv.DictReader(f) if r["result"] in ("yes", "no")
                   and (start is None or r["market_date"] >= start) and (end is None or r["market_date"] < end)]
    candles = load_candles(candles_csv)

    # under-10c calibration and spreads from the same snapshot candles
    by_ts = {t: {c["ts"]: c for c in cs} for t, cs in candles.items()}
    simple = {t: [(c["ts"], c["ask"]) for c in cs] for t, cs in candles.items()}
    asks, wins, spreads = [], 0, []
    for row, status in take_snapshots(markets, simple, tz):
        if status != "ok":
            continue
        ask = Decimal(row["yes_ask"])
        end = datetime.fromisoformat(row["candle_end_utc"].replace("Z", "+00:00"))
        c = by_ts[row["ticker"]].get(int(end.timestamp()))
        if c and c["bid"] and Decimal(c["bid"]) > 0:
            spreads.append(float(ask - Decimal(c["bid"])) * 100)
        if ask < Decimal("0.10"):
            asks.append(float(ask))
            wins += row["result"] == "yes"
    n = len(asks)
    lo, hi = wilson(wins, n)

    vol = defaultdict(float)
    for m in markets:
        vol[m["event_ticker"]] += float(m["volume_fp"] or 0)

    trades, _ = build_trades(markets, candles, {}, tz)
    s = summarize(trades, "centicent")
    by_day = defaultdict(float)
    for t in trades:
        by_day[t["market_date"]] += float(t["pnl_centicent"])
    blo, bhi = bootstrap_total(list(by_day.values()), n_boot=5000) if by_day else (0.0, 0.0)

    srcs = sorted({m["settlement_source"] or "?" for m in markets})
    return {
        "series": series, "city": city, "days": len({m["market_date"] for m in markets}),
        "sources": "; ".join(srcs),
        "u10_n": n, "u10_avg_ask_c": round(sum(asks) / n * 100, 2) if n else "",
        "u10_won_pct": round(wins / n * 100, 2) if n else "",
        "u10_gap_pp": round((wins / n - sum(asks) / n) * 100, 2) if n else "",
        "u10_ci_low_pct": round(lo * 100, 1) if n else "", "u10_ci_high_pct": round(hi * 100, 1) if n else "",
        "median_spread_c": round(median(spreads), 1) if spreads else "",
        "median_daily_volume": round(median(vol.values())) if vol else "",
        "no_trades": s["trades"], "no_pnl": round(float(s["pnl"]), 2),
        "no_roc_pct": round(float(s["roc"]) * 100, 2), "no_ci_low": round(blo, 2), "no_ci_high": round(bhi, 2),
    }


def rank(rows: list[dict]) -> list[dict]:
    """Mean of four ranks (1 = best); cities missing a metric rank last on it."""
    keys = [("u10_gap_pp", False), ("median_spread_c", False), ("median_daily_volume", True), ("no_roc_pct", True)]
    for k, high_good in keys:
        have = sorted((r for r in rows if r[k] != ""), key=lambda r: r[k], reverse=high_good)
        for i, r in enumerate(have, 1):
            r[f"rank_{k}"] = i
        for r in rows:
            r.setdefault(f"rank_{k}", len(rows))
    for r in rows:
        r["mean_rank"] = round(sum(r[f"rank_{k}"] for k, _ in keys) / len(keys), 2)
    return sorted(rows, key=lambda r: r["mean_rank"])


def holds_up(train: dict, test: dict) -> tuple[bool, list[str]]:
    fails = []
    if test["u10_gap_pp"] == "" or test["u10_gap_pp"] >= 0:
        fails.append("under-10c gap not negative")
    if test["no_pnl"] <= 0:
        fails.append("NO P&L not positive")
    if test["median_spread_c"] == "" or (train["median_spread_c"] != "" and test["median_spread_c"] > 2 * train["median_spread_c"]):
        fails.append("spread more than doubled")
    if test["median_daily_volume"] == "" or (train["median_daily_volume"] != "" and test["median_daily_volume"] < 0.5 * train["median_daily_volume"]):
        fails.append("volume fell by more than half")
    return (not fails), fails


def _write(path: Path, rows: list[dict]) -> None:
    cols = COLUMNS + [c for c in rows[0] if c not in COLUMNS] if rows else COLUMNS
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--manifest", type=Path, default=Path("data/cities/manifest.json"))
    p.add_argument("--out-dir", type=Path, default=Path("data/cities"))
    p.add_argument("--cutoff", help="first held-back market date (default: last date - 61 days)")
    args = p.parse_args(argv)
    man = json.loads(args.manifest.read_text())

    if args.cutoff:
        cutoff = args.cutoff
    else:
        last = max(max(r["market_date"] for r in csv.DictReader(Path(i["markets_csv"]).open(encoding="utf-8")))
                   for i in man.values())
        from datetime import date, timedelta
        cutoff = (date.fromisoformat(last) - timedelta(days=61 - 1)).isoformat()
    print(f"ranking period: before {cutoff}; held back: {cutoff} onward", file=sys.stderr)

    train, test = [], {}
    for series, info in man.items():
        m, c = Path(info["markets_csv"]), Path(info["candles_csv"])
        train.append(analyze(series, m, c, end=cutoff))
        test[series] = analyze(series, m, c, start=cutoff)
        print(f"done {series}", file=sys.stderr)
    train = rank(train)
    for r in train:
        ok, why = holds_up(r, test[r["series"]])
        r["holds_up"] = "yes" if ok else "no"
        r["fails"] = "; ".join(why)
    _write(args.out_dir / "city_compare_rank_period.csv", train)
    _write(args.out_dir / "city_compare_held_back.csv", [test[r["series"]] for r in train])
    print(json.dumps({"cutoff": cutoff}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
