"""Does the forecast add information on top of the market? Walk-forward blend test, NYC.

PAPER ANALYSIS ONLY: reads saved CSVs, places nothing.

Uses the walk-forward NBM+GFS model and normalized market mids from
forecast_model.py (same day-snapshots, no look-ahead). For each snapshot:

    p_blend = w * p_market + (1 - w) * p_model

w is picked on a grid (0, 0.01, ..., 1) to minimize mean log loss over
earlier scored days of the same snapshot whose outcome was already known
(market date <= D - SETTLE_LAG_DAYS), expanding window, at least
MIN_PAST_DAYS of them. Day D is then scored with that w. w = 1 means the
forecast adds nothing.

Blend and market are compared on Brier and log loss (Kalshi's result), with
a day bootstrap 95% CI for the difference; also on edge-of-day-high days
(NWS CLI high time before 03:00 or from 21:00 local standard time) and the
other days separately. Edge days are only known after the fact, so that
split is a diagnostic, not a tradeable filter.

Settings fixed before looking at results.

    python -m kalshi_weather.forecast_blend --markets ... --candles ... --forecasts ... --cli ...
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from kalshi_weather import forecast_model as fm
from kalshi_weather.backtest_no import load_candles
from kalshi_weather.no_robustness import edge_kind

GRID = [i / 100 for i in range(101)]
MIN_PAST_DAYS = 30
SETTLE_LAG_DAYS = fm.SETTLE_LAG_DAYS
OBJECTIVE = "logloss"

OUT_COLUMNS = ["market_date", "period", "snapshot", "edge", "w", "n_past",
               "brier_market", "brier_model", "brier_blend",
               "logloss_market", "logloss_model", "logloss_blend"]


def mix(pm: list[float], pf: list[float], w: float) -> list[float]:
    return [w * a + (1 - w) * b for a, b in zip(pm, pf)]


def best_w(past: list[dict]) -> float:
    """Grid w minimizing mean OBJECTIVE over past rows (ties -> larger w, i.e. trust the market)."""
    score = fm.logloss if OBJECTIVE == "logloss" else fm.brier
    best = None
    for w in GRID:
        s = statistics.fmean(score(mix(r["_p_market"], r["_p_model"], w), r["_win"]) for r in past)
        if best is None or s <= best[0]:
            best = (s, w)
    return best[1]


def blend_rows(rows: list[dict], edge: dict[str, str]) -> list[dict]:
    """rows: forecast_model.build output for the PRIMARY model."""
    out = []
    by_snap = defaultdict(list)
    for r in rows:
        by_snap[r["snapshot"]].append(r)
    for snap, rs in by_snap.items():
        rs.sort(key=lambda r: r["market_date"])
        for r in rs:
            d = date.fromisoformat(r["market_date"])
            cutoff = (d - timedelta(days=SETTLE_LAG_DAYS)).isoformat()
            past = [x for x in rs if x["market_date"] <= cutoff]
            if len(past) < MIN_PAST_DAYS:
                continue
            w = best_w(past)
            pb = mix(r["_p_market"], r["_p_model"], w)
            win = r["_win"]
            out.append({
                "market_date": r["market_date"], "period": r["period"], "snapshot": snap,
                "edge": edge.get(r["market_date"], ""), "w": w, "n_past": len(past),
                "brier_market": fm.brier(r["_p_market"], win), "brier_model": fm.brier(r["_p_model"], win),
                "brier_blend": fm.brier(pb, win),
                "logloss_market": fm.logloss(r["_p_market"], win),
                "logloss_model": fm.logloss(r["_p_model"], win), "logloss_blend": fm.logloss(pb, win),
            })
    out.sort(key=lambda r: (r["market_date"], fm.SNAPS.index(r["snapshot"])))
    return out


def compare(sel: list[dict], a: str = "blend", b: str = "market") -> dict:
    out = {"n": len(sel), "days": len({r["market_date"] for r in sel})}
    for k in ("brier", "logloss"):
        by_day = defaultdict(list)
        for r in sel:
            by_day[r["market_date"]].append(r[f"{k}_{a}"] - r[f"{k}_{b}"])
        out[f"{k}_{a}"] = statistics.fmean(r[f"{k}_{a}"] for r in sel)
        out[f"{k}_{b}"] = statistics.fmean(r[f"{k}_{b}"] for r in sel)
        out[f"{k}_diff"] = out[f"{k}_{a}"] - out[f"{k}_{b}"]
        out[f"{k}_ci"] = fm.boot_mean_ci([statistics.fmean(v) for v in by_day.values()])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--markets", type=Path, required=True)
    ap.add_argument("--candles", type=Path, required=True)
    ap.add_argument("--forecasts", type=Path, required=True)
    ap.add_argument("--cli", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("data/forecast_blend_scores.csv"))
    args = ap.parse_args(argv)

    days = fm.load_markets(args.markets)
    cli_rows = json.loads(args.cli.read_text(encoding="utf-8"))
    cli = {r["valid"]: r for r in cli_rows}
    highs = fm.settled_highs(days, cli)
    rows, _, _, _ = fm.build(days, load_candles(args.candles), fm.load_forecasts(args.forecasts), highs)
    rows = [r for r in rows if r["model"] == fm.PRIMARY]
    edge = {d.isoformat(): ("yes" if edge_kind(cli.get(d.isoformat(), {}).get("high_time")) in ("early", "late")
                            else "no" if edge_kind(cli.get(d.isoformat(), {}).get("high_time")) == "no" else "")
            for d in days}

    out = blend_rows(rows, edge)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=OUT_COLUMNS)
        w.writeheader()
        w.writerows(out)

    print(f"blend of market and {fm.MODEL_LABEL[fm.PRIMARY]} model; w chosen walk-forward on past {OBJECTIVE}")
    print("\n=== Learned weight on the market (w), per snapshot")
    for s in fm.SNAPS:
        ws = [r["w"] for r in out if r["snapshot"] == s]
        last = [r for r in out if r["snapshot"] == s][-1]
        print(f"  {s:13} days {len(ws):3}  w median {statistics.median(ws):.2f}  "
              f"min {min(ws):.2f}  max {max(ws):.2f}  final {last['w']:.2f}")

    def show(title, groups):
        print(f"\n=== {title} (diff = blend - market; day bootstrap 95% CI; negative = blend better)")
        print("  group                         n   Brier blend  mkt   diff [CI]               "
              "LogLoss blend  mkt   diff [CI]")
        for name, sel in groups:
            if not sel:
                continue
            c = compare(sel)
            print(f"  {name:27} {c['n']:5}  {c['brier_blend']:.4f} {c['brier_market']:.4f} "
                  f"{c['brier_diff']:+.4f} [{c['brier_ci'][0]:+.4f}, {c['brier_ci'][1]:+.4f}]   "
                  f"{c['logloss_blend']:.4f} {c['logloss_market']:.4f} {c['logloss_diff']:+.4f} "
                  f"[{c['logloss_ci'][0]:+.4f}, {c['logloss_ci'][1]:+.4f}]")

    groups = []
    for s in fm.SNAPS + [None]:
        for per in ("NWS", "TWC", None):
            groups.append((f"{s or 'ALL'} | {per or 'ALL'}",
                           [r for r in out if (s is None or r["snapshot"] == s)
                            and (per is None or r["period"] == per)]))
    show("Blend vs market", groups)

    groups = []
    for e, lab in (("yes", "edge days"), ("no", "other days")):
        for s in fm.SNAPS + [None]:
            groups.append((f"{lab} | {s or 'ALL'}",
                           [r for r in out if r["edge"] == e and (s is None or r["snapshot"] == s)]))
    show("Edge-of-day-high days vs other days", groups)

    # Upper bound, NOT a result: the single w that would have been best in
    # hindsight on all scored days (look-ahead). If even this barely beats the
    # market, the forecast carries little information the price lacks.
    print("\n=== Hindsight upper bound (LOOK-AHEAD, diagnostic only): best fixed w on all scored days")
    by_snap = defaultdict(list)
    for r in rows:
        by_snap[r["snapshot"]].append(r)
    for s in fm.SNAPS:
        rs = by_snap[s]
        w = best_w(rs)
        ll_b = statistics.fmean(fm.logloss(mix(r["_p_market"], r["_p_model"], w), r["_win"]) for r in rs)
        ll_m = statistics.fmean(fm.logloss(r["_p_market"], r["_win"]) for r in rs)
        br_b = statistics.fmean(fm.brier(mix(r["_p_market"], r["_p_model"], w), r["_win"]) for r in rs)
        br_m = statistics.fmean(fm.brier(r["_p_market"], r["_win"]) for r in rs)
        print(f"  {s:13} n {len(rs):3}  w {w:.2f}  log loss {ll_b:.4f} vs {ll_m:.4f} ({ll_b - ll_m:+.4f})  "
              f"Brier {br_b:.4f} vs {br_m:.4f} ({br_b - br_m:+.4f})")

    # does the model alone do relatively better on edge days?
    print("\n=== Model alone vs market, by edge (diff = model - market)")
    for e, lab in (("yes", "edge days"), ("no", "other days")):
        sel = [r for r in out if r["edge"] == e]
        c = compare(sel, a="model")
        print(f"  {lab:11} n {c['n']:4}  Brier diff {c['brier_diff']:+.4f} "
              f"[{c['brier_ci'][0]:+.4f}, {c['brier_ci'][1]:+.4f}]  log loss diff {c['logloss_diff']:+.4f} "
              f"[{c['logloss_ci'][0]:+.4f}, {c['logloss_ci'][1]:+.4f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
