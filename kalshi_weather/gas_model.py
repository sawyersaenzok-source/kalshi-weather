"""Walk-forward model for the DAILY AAA gas markets, scored against the market mid.

PAPER ANALYSIS ONLY: reads saved CSVs, places nothing.

Everything below was fixed, and committed, before the model was run.

Information at a snapshot (gas_calibration.SNAPSHOTS for KXAAAGASD: 10:00,
16:00 and 22:00 ET on D-1, forecasting AAA's print for D):
  * AAA prints up to D-1. The D-1 print counts only once Kalshi had settled a
    market on it (settlement_ts); otherwise that snapshot is skipped.
  * EIA spot prices up to the date EIA had published by then (eia.published_through:
    weekly releases, so the newest price is 1 to 10 days old).

Forecast: AAA(D) = AAA(D-1) + change; change is OLS without intercept on
  da1, da2 = AAA's changes on D-1 and D-2 (momentum)
  w1 = wholesale move from D-8 to D-1, w2 = from D-15 to D-8; NY Harbor / Gulf
       Coast average. The unpublished part of a move counts as zero.
Walk-forward: day D is fitted only on days before D (expanding window, at least
MIN_TRAIN), with every training row built as it looked at its own snapshot.

Probability: P(AAA(D) > X) from a Gaussian-kernel distribution of the model's
last ERR_WINDOW (at least MIN_ERR) genuine out-of-sample errors, with
Silverman's bandwidth. No distribution shape is assumed.

Market: mid = (yes_bid + yes_ask) / 2 at the snapshot; no bid counts as 0, no
ask as 1. MAIN SET = spread of 10c or less, because the mid of a 30c/70c quote
isn't a forecast. The set of all quoted contracts is reported as well.

Scores: per contract Brier (p - y)^2 and log loss (p clipped at EPS), averaged
within each date-snapshot, then over date-snapshots. Contracts on a date share
one outcome, so 95% intervals resample whole dates.

Gate (as for weather): a trading backtest runs only if the PRIMARY model has
both lower Brier and lower log loss than the market, main set, all snapshots
pooled. Backtest rule, also as for weather: 1 YES at the ask or 1 NO at 1 - bid
when the model's edge exceeds the fee plus 2c, $0.0001 fee rounding.

Other models, for information only: "momentum" (da1, da2) and "no_change".

    python -m kalshi_weather.gas_model
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from kalshi_weather.backtest_no import taker_fee
from kalshi_weather.calibration import snapshot_utc
from kalshi_weather.eia import load_wide, published_through
from kalshi_weather.forecast_model import phi, summarize_trades
from kalshi_weather.gas_calibration import SNAPSHOTS, load, take_snapshots
from kalshi_weather.gas_history import write_rows
from kalshi_weather.gas_wholesale import AsOf, daily_changes, load_aaa

DAILY = "KXAAAGASD"
MIN_TRAIN = 30
MIN_ERR = 20
ERR_WINDOW = 60
EPS = 0.001
MAX_SPREAD = 0.10
EDGE = Decimal("0.02")
MODELS = {"momentum+wholesale": ("da1", "da2", "w1", "w2"), "momentum": ("da1", "da2"), "no_change": ()}
PRIMARY = "momentum+wholesale"

PRED_COLUMNS = ["market_date", "snapshot", "model", "eia_through", "forecast", "actual", "error", "n_train"]
SCORE_COLUMNS = ["market_date", "snapshot", "model", "ticker", "threshold", "yes_bid", "yes_ask",
                 "mid", "p_model", "result"]
TRADE_COLUMNS = ["market_date", "snapshot", "ticker", "side", "p_model", "yes_bid", "yes_ask",
                 "price", "fee", "result", "pnl"]


def day(n: int) -> timedelta:
    return timedelta(days=n)


def known_move(w: AsOf, start: date, end: date, through: date) -> float | None:
    """W(end) - W(start) using only prices dated on or before `through`."""
    a, b = w(min(end, through)), w(min(start, through))
    return None if a is None or b is None else a - b


def features(d: date, at: datetime, dA: dict, hubs: list[AsOf]) -> dict | None:
    """Features for day d as they could be computed at time `at` (on d-1)."""
    if d - day(1) not in dA or d - day(2) not in dA:
        return None
    thr = published_through(at)
    w1 = [known_move(h, d - day(8), d - day(1), thr) for h in hubs]
    w2 = [known_move(h, d - day(15), d - day(8), thr) for h in hubs]
    if None in w1 or None in w2:
        return None
    return {"da1": dA[d - day(1)], "da2": dA[d - day(2)],
            "w1": statistics.fmean(w1), "w2": statistics.fmean(w2), "through": thr}


def fit(X: list[list[float]], y: list[float]) -> list[float]:
    """OLS without intercept, by Gauss-Jordan on the normal equations."""
    p = len(X[0])
    M = [[sum(r[i] * r[j] for r in X) for j in range(p)] + [sum(r[i] * v for r, v in zip(X, y))]
         for i in range(p)]
    for c in range(p):
        piv = max(range(c, p), key=lambda r: abs(M[r][c]))
        if abs(M[piv][c]) < 1e-12:
            return [0.0] * p
        M[c], M[piv] = M[piv], M[c]
        for r in range(p):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
    return [M[i][p] / M[i][i] for i in range(p)]


def walk_forward(aaa: dict, feats: dict, names: tuple) -> dict:
    """{d: (forecast of AAA(d), n_train)}; each d uses only training days before d."""
    out, days = {}, sorted(feats)
    for d in days:
        train = [t for t in days if t < d]
        if len(train) < MIN_TRAIN:
            continue
        change = 0.0
        if names:
            beta = fit([[feats[t][n] for n in names] for t in train],
                       [aaa[t] - aaa[t - day(1)] for t in train])
            change = sum(b * feats[d][n] for b, n in zip(beta, names))
        out[d] = (aaa[d - day(1)] + change, len(train))
    return out


def past_errors(preds: dict, aaa: dict, d: date) -> list[float]:
    return [aaa[t] - preds[t][0] for t in sorted(preds) if t < d][-ERR_WINDOW:]


def prob_above(x: float, forecast: float, errs: list[float]) -> float:
    h = max(1.06 * statistics.stdev(errs) * len(errs) ** -0.2, 1e-4)
    return statistics.fmean(phi((forecast + e - x) / h) for e in errs)


def first_settled(markets: list[dict]) -> dict[date, datetime]:
    out = {}
    for m in markets:
        t = datetime.fromisoformat(m["settlement_ts"].replace("Z", "+00:00"))
        d = date.fromisoformat(m["market_date"])
        out[d] = min(out.get(d, t), t)
    return out


def brier(p: float, y: int) -> float:
    return (p - y) ** 2


def logloss(p: float, y: int) -> float:
    p = min(max(p, EPS), 1 - EPS)
    return -math.log(p if y else 1 - p)


def contracts(markets, asks, bids):
    """{(date, snapshot): [contract]} for the daily series, quoted on at least one side."""
    out = defaultdict(list)
    for r, status in take_snapshots([m for m in markets if m["series"] == DAILY], asks, bids):
        if status not in ("ok", "no ask"):
            continue
        ask, bid = min(float(r["yes_ask"]), 1.0), float(r["yes_bid"] or 0)
        if ask >= 1 and bid <= 0:
            continue
        out[(date.fromisoformat(r["market_date"]), r["snapshot"])].append(
            {"ticker": r["ticker"], "x": float(r["threshold"]), "bid": bid, "ask": ask,
             "mid": (bid + ask) / 2, "y": int(r["result"] == "yes"),
             "main": round(ask - bid, 6) <= MAX_SPREAD})
    return out


def build(aaa, hubs, settled, quotes):
    """(prediction rows, scored contract rows, skip counts)."""
    dA = daily_changes(aaa)
    preds_out, rows, skips = [], [], defaultdict(int)
    for label, off, hour in SNAPSHOTS[DAILY]:
        feats, late = {}, set()
        for d in sorted(dA):
            at = snapshot_utc(d, off, hour)
            f = features(d, at, dA, hubs)
            if f is None:
                continue
            feats[d] = f
            if d - day(1) not in settled or settled[d - day(1)] > at:
                late.add(d)  # AAA(D-1) not known yet: usable for later training, not scored
        for model, names in MODELS.items():
            preds = walk_forward(aaa, feats, names)
            for d, (fc, n) in preds.items():
                errs = past_errors(preds, aaa, d)
                if len(errs) < MIN_ERR:
                    continue
                if d in late:
                    skips[(label, model)] += 1
                    continue
                preds_out.append({"market_date": d.isoformat(), "snapshot": label, "model": model,
                                  "eia_through": feats[d]["through"].isoformat(), "forecast": round(fc, 5),
                                  "actual": aaa[d], "error": round(aaa[d] - fc, 5), "n_train": n})
                for c in quotes.get((d, label), []):
                    rows.append(dict(c, market_date=d.isoformat(), snapshot=label, model=model,
                                     p=prob_above(c["x"], fc, errs)))
    return preds_out, rows, skips


def ratio_ci(groups: list[list[float]], boot: int = 10000, seed: int = 11) -> tuple[float, float]:
    """95% CI for the mean of all values, resampling whole groups (dates)."""
    rng = random.Random(seed)
    g = [(len(v), sum(v)) for v in groups]
    xs = []
    for _ in range(boot):
        s = rng.choices(g, k=len(g))
        xs.append(sum(v for _, v in s) / sum(n for n, _ in s))
    xs.sort()
    return xs[int(0.025 * boot)], xs[int(0.975 * boot) - 1]


def compare(rows, model, snapshot=None, main_only=True) -> dict | None:
    cells = defaultdict(list)
    for r in rows:
        if (r["model"] == model and (snapshot is None or r["snapshot"] == snapshot)
                and (r["main"] or not main_only)):
            cells[(r["market_date"], r["snapshot"])].append(r)
    if not cells:
        return None
    out = {"contracts": sum(map(len, cells.values())), "n": len(cells), "dates": len({k[0] for k in cells})}
    for name, f in (("brier", brier), ("logloss", logloss)):
        by_date, mod, mkt = defaultdict(list), [], []
        for (d, _), cs in cells.items():
            a = statistics.fmean(f(c["p"], c["y"]) for c in cs)
            b = statistics.fmean(f(c["mid"], c["y"]) for c in cs)
            mod.append(a)
            mkt.append(b)
            by_date[d].append(a - b)
        out[f"{name}_model"], out[f"{name}_market"] = statistics.fmean(mod), statistics.fmean(mkt)
        out[f"{name}_diff"] = out[f"{name}_model"] - out[f"{name}_market"]
        out[f"{name}_ci"] = ratio_ci(list(by_date.values()))
    return out


def gate_passes(c: dict) -> bool:
    return c["brier_diff"] < 0 and c["logloss_diff"] < 0


def backtest(rows) -> list[dict]:
    trades = []
    for r in rows:
        if r["model"] != PRIMARY:
            continue
        bid, ask, p = Decimal(str(r["bid"])), Decimal(str(r["ask"])), Decimal(str(r["p"]))
        sides = []
        if ask < 1:
            sides.append(("YES", ask, p, r["y"] == 1))
        if bid > 0:
            sides.append(("NO", 1 - bid, 1 - p, r["y"] == 0))
        for side, price, prob, won in sides:
            fee = taker_fee(price, 1, "centicent")
            if prob - price > fee + EDGE:
                trades.append({"market_date": r["market_date"], "snapshot": r["snapshot"],
                               "ticker": r["ticker"], "side": side, "p_model": round(r["p"], 4),
                               "yes_bid": r["bid"], "yes_ask": r["ask"], "price": str(price),
                               "fee": str(fee), "result": "yes" if r["y"] else "no",
                               "pnl": str((1 if won else 0) - price - fee)})
    return trades


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=Path("data/gas"))
    args = ap.parse_args(argv)
    markets, asks, bids = load(args.dir / "manifest.json")
    aaa = load_aaa(args.dir / "aaa_daily.csv")
    wide = load_wide(args.dir / "eia_spot_daily.csv")
    hubs = [AsOf(wide["nyh_conv_gas"]), AsOf(wide["usgc_conv_gas"])]
    settled = first_settled([m for m in markets if m["series"] == DAILY])
    preds, rows, skips = build(aaa, hubs, settled, contracts(markets, asks, bids))

    write_rows(args.dir / "gas_model_predictions.csv", PRED_COLUMNS, preds)
    write_rows(args.dir / "gas_model_scores.csv", SCORE_COLUMNS, [
        {"market_date": r["market_date"], "snapshot": r["snapshot"], "model": r["model"], "ticker": r["ticker"],
         "threshold": r["x"], "yes_bid": r["bid"], "yes_ask": r["ask"], "mid": round(r["mid"], 4),
         "p_model": round(r["p"], 5), "result": "yes" if r["y"] else "no"} for r in rows])

    labels = [s[0] for s in SNAPSHOTS[DAILY]]
    print("Forecast accuracy (cents):")
    for model in MODELS:
        for lab in labels:
            e = [100 * p["error"] for p in preds if p["model"] == model and p["snapshot"] == lab]
            print(f"  {model:19} {lab}: n {len(e)}, skipped (AAA D-1 not settled) {skips[(lab, model)]}, "
                  f"mean error {statistics.fmean(e):+.2f}, MAE {statistics.fmean(map(abs, e)):.2f}, "
                  f"RMSE {math.sqrt(statistics.fmean(x * x for x in e)):.2f}")
    main_preds = [p for p in preds if p["model"] == PRIMARY]
    ages = [(date.fromisoformat(p["market_date"]) - date.fromisoformat(p["eia_through"])).days - 1
            for p in main_preds]
    print(f"Scored dates: {min(p['market_date'] for p in main_preds)} .. {max(p['market_date'] for p in main_preds)}")
    print(f"Newest EIA price at the snapshot: {min(ages)} to {max(ages)} days old, mean {statistics.fmean(ages):.1f}")

    table = []
    for main_only in (True, False):
        print(f"\n{'MAIN SET (spread <= 10c)' if main_only else 'ALL quoted contracts'}; diff = model - market")
        for model in MODELS:
            for lab in labels + [None]:
                c = compare(rows, model, lab, main_only)
                if c is None:
                    continue
                table.append(dict(c, model=model, snapshot=lab or "All", set="main" if main_only else "all"))
                print(f"  {model:19} {lab or 'All':13} contracts {c['contracts']:5} dates {c['dates']:3}  "
                      + "  ".join(f"{k} {c[k + '_model']:.4f} vs {c[k + '_market']:.4f}, diff {c[k + '_diff']:+.4f} "
                                  f"[{c[k + '_ci'][0]:+.4f},{c[k + '_ci'][1]:+.4f}]" for k in ("brier", "logloss")))
    (args.dir / "gas_model_table.json").write_text(json.dumps(table, indent=1))

    g = compare(rows, PRIMARY)
    ok = gate_passes(g)
    print(f"\nGATE ({PRIMARY}, main set, all snapshots): Brier diff {g['brier_diff']:+.4f}, "
          f"log loss diff {g['logloss_diff']:+.4f} -> {'PASS' if ok else 'FAIL, no trading backtest'}")
    if ok:
        trades = backtest(rows)
        write_rows(args.dir / "gas_model_trades.csv", TRADE_COLUMNS, trades)
        for lab in labels + [None]:
            t = [x for x in trades if lab is None or x["snapshot"] == lab]
            if t:
                s = summarize_trades(t)
                print(f"  {lab or 'All'}: {s['trades']} trades, {s['won']} won, P&L ${s['pnl']:+.2f} "
                      f"[{s['ci'][0]:+.2f}, {s['ci'][1]:+.2f}], return on capital {100 * s['roc']:+.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
