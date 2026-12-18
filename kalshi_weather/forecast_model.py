"""Forecast probability model for NYC daily-high brackets, scored against the market.

PAPER ANALYSIS ONLY: reads saved CSVs, places nothing.

At each snapshot (calibration.SNAPSHOTS: 11:00 and 18:00 ET the day before,
08:00 ET on the day):

1. Forecast: for NBM (IEM model "NBS") and GFS MOS, the latest run whose
   available_at_utc is at or before the snapshot (no look-ahead). Feature =
   max(daytime_max_f, max_hourly_in_climate_day_f). BLEND = mean of the two.
2. Probability: settled high ~ Normal(feature + bias, sigma), integrated over
   each bracket's whole-degree range (lo - 0.5, hi + 0.5). bias and sigma are
   the mean and SD of past errors (settled high - feature) for the same model
   and snapshot. Walk-forward: day D uses only days D' <= D - SETTLE_LAG_DAYS
   (D-1 has not settled at the D-1 snapshots, and may not have at 08:00 on D),
   within the last WINDOW_DAYS, with at least MIN_TRAIN of them.
3. Market: mid = (yes_bid + yes_ask) / 2 from the hourly candle at the
   snapshot (as in calibration.py); a yes_ask of $1.00 means no offer and is
   used as 1.00. Mids are normalized to sum to 1 per day. A day-snapshot is
   scored only if every bracket has a candle and the model has enough history,
   so model and market are always scored on the same day-snapshots.
4. Scores: multi-category Brier (sum over brackets of (p - outcome)^2) and log
   loss (-ln p of the bracket Kalshi settled YES, p clipped at EPS). Ground
   truth is Kalshi's result. Differences get a day bootstrap 95% CI.
5. Trading backtest, run only if the gate passes (PRIMARY model's pooled Brier
   AND log loss both lower than the market's): buy 1 YES at the ask when
   p - ask > fee + EDGE, or 1 NO at 1 - yes_bid when (1 - p) - (1 - yes_bid) >
   fee + EDGE; $0.0001 fee rounding.

Settled high for training errors: Kalshi's expiration_value; where Kalshi's
historical endpoint left it blank (28 days), the NWS CLI high, used only after
checking it falls inside the bracket Kalshi settled YES.

All settings below were fixed before looking at any results.

    python -m kalshi_weather.forecast_model \
        --markets data/kxhighny_..._markets.csv --candles data/kxhighny_..._candles_1h.csv \
        --forecasts data/knyc_mos_20251217_20261216.csv --cli data/knyc_cli_2025_2026.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from kalshi_weather.backtest_no import candle_at, load_candles, taker_fee
from kalshi_weather.calibration import SNAPSHOTS, period, snapshot_utc

WINDOW_DAYS = 60
MIN_TRAIN = 20
SETTLE_LAG_DAYS = 2
SIGMA_FLOOR = 1.0
EPS = 0.001
EDGE = Decimal("0.02")
FEE_RULE = "centicent"
MODELS = ["NBS", "GFS", "BLEND"]
PRIMARY = "BLEND"
MODEL_LABEL = {"NBS": "NBM", "GFS": "GFS", "BLEND": "NBM+GFS"}
SNAPS = [s[0] for s in SNAPSHOTS]

SCORE_COLUMNS = ["market_date", "period", "snapshot", "model", "feature_f", "bias_f", "sigma_f",
                 "n_train", "settled_high", "winner", "brier_model", "brier_market",
                 "logloss_model", "logloss_market", "probs_model", "probs_market"]
TRADE_COLUMNS = ["market_date", "period", "snapshot", "ticker", "yes_sub_title", "side", "p_model",
                 "yes_bid", "yes_ask", "price", "fee", "edge", "result", "pnl"]


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _num(s: str) -> float | None:
    return float(s) if s not in ("", None) else None


def phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


# ------------------------------------------------------------------ inputs

def load_markets(path: Path) -> dict[date, list[dict]]:
    with path.open(encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["result"] in ("yes", "no")]
    days = defaultdict(list)
    for r in rows:
        r["lo"] = int(r["yes_low_f"]) if r["yes_low_f"] else None
        r["hi"] = int(r["yes_high_f"]) if r["yes_high_f"] else None
        days[date.fromisoformat(r["market_date"])].append(r)
    for d, ms in days.items():
        ms.sort(key=lambda m: -math.inf if m["lo"] is None else m["lo"])
        if sum(m["result"] == "yes" for m in ms) != 1:
            raise ValueError(f"{d}: expected exactly one YES bracket")
    return dict(days)


def settled_highs(days: dict[date, list[dict]], cli: dict[str, dict]) -> dict[date, float]:
    out = {}
    for d, ms in days.items():
        ev = {float(m["expiration_value"]) for m in ms if m["expiration_value"]}
        win = next(m for m in ms if m["result"] == "yes")
        if ev:
            out[d] = ev.pop()
            continue
        h = cli.get(d.isoformat(), {}).get("high")
        if h is not None and (win["lo"] is None or h >= win["lo"]) and (win["hi"] is None or h <= win["hi"]):
            out[d] = float(h)
    return out


def load_forecasts(path: Path) -> dict[tuple[date, str], list[dict]]:
    by = defaultdict(list)
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            vals = [v for v in (_num(r["daytime_max_f"]), _num(r["max_hourly_in_climate_day_f"])) if v is not None]
            if not vals:
                continue
            by[(date.fromisoformat(r["target_date"]), r["model"])].append(
                {"available_at": _ts(r["available_at_utc"]), "runtime": r["runtime_utc"],
                 "feature": max(vals)})
    for v in by.values():
        v.sort(key=lambda x: x["available_at"])
    return dict(by)


def feature_at(fc: dict, d: date, model: str, at: datetime) -> float | None:
    """Latest run available at or before `at`; BLEND needs both models."""
    if model == "BLEND":
        parts = [feature_at(fc, d, m, at) for m in ("NBS", "GFS")]
        return None if None in parts else sum(parts) / 2
    best = None
    for r in fc.get((d, model), []):
        if r["available_at"] <= at:
            best = r
    return best["feature"] if best else None


def market_probs(ms: list[dict], candles: dict, at: datetime) -> tuple[list[float], list[dict]] | None:
    mids, quotes = [], []
    for m in ms:
        if not (_ts(m["open_time"]) < at < _ts(m["close_time"])):
            return None
        c = candle_at(candles.get(m["ticker"], []), at)
        if c is None or c["ask"] == "":
            return None
        bid, ask = Decimal(c["bid"] or "0"), Decimal(c["ask"])
        mids.append(float(bid + ask) / 2)
        quotes.append({"bid": bid, "ask": ask})
    total = sum(mids)
    return [x / total for x in mids], quotes


def model_probs(ms: list[dict], mu: float, sigma: float) -> list[float]:
    out = []
    for m in ms:
        upper = 1.0 if m["hi"] is None else phi((m["hi"] + 0.5 - mu) / sigma)
        lower = 0.0 if m["lo"] is None else phi((m["lo"] - 0.5 - mu) / sigma)
        out.append(upper - lower)
    total = sum(out)
    return [p / total for p in out]


def brier(p: list[float], win: int) -> float:
    return sum((x - (i == win)) ** 2 for i, x in enumerate(p))


def logloss(p: list[float], win: int) -> float:
    return -math.log(max(p[win], EPS))


# ------------------------------------------------------------------- build

def build(days, candles, fc, highs):
    """One score row per (day, snapshot, model) that model and market can both price."""
    # forecast feature and error per (model, snapshot, day)
    feats, errs = defaultdict(dict), defaultdict(dict)
    for d in days:
        for label, off, hour in SNAPSHOTS:
            at = snapshot_utc(d, off, hour)
            for model in MODELS:
                f = feature_at(fc, d, model, at)
                if f is None:
                    continue
                feats[(model, label)][d] = f
                if d in highs:
                    errs[(model, label)][d] = highs[d] - f

    rows, quotes_by = [], {}
    for d in sorted(days):
        ms = days[d]
        win = next(i for i, m in enumerate(ms) if m["result"] == "yes")
        for label, off, hour in SNAPSHOTS:
            at = snapshot_utc(d, off, hour)
            mk = market_probs(ms, candles, at)
            if mk is None:
                continue
            p_mkt, quotes = mk
            for model in MODELS:
                f = feats[(model, label)].get(d)
                if f is None:
                    continue
                train = [e for d2, e in errs[(model, label)].items()
                         if d - timedelta(days=WINDOW_DAYS + SETTLE_LAG_DAYS - 1) <= d2 <= d - timedelta(days=SETTLE_LAG_DAYS)]
                if len(train) < MIN_TRAIN:
                    continue
                bias = statistics.fmean(train)
                sigma = max(statistics.stdev(train), SIGMA_FLOOR)
                p_mod = model_probs(ms, f + bias, sigma)
                rows.append({
                    "market_date": d.isoformat(), "period": period(d), "snapshot": label, "model": model,
                    "feature_f": round(f, 2), "bias_f": round(bias, 3), "sigma_f": round(sigma, 3),
                    "n_train": len(train), "settled_high": highs.get(d, ""), "winner": ms[win]["ticker"],
                    "brier_model": brier(p_mod, win), "brier_market": brier(p_mkt, win),
                    "logloss_model": logloss(p_mod, win), "logloss_market": logloss(p_mkt, win),
                    "probs_model": " ".join(f"{x:.4f}" for x in p_mod),
                    "probs_market": " ".join(f"{x:.4f}" for x in p_mkt),
                    "_p_model": p_mod, "_p_market": p_mkt, "_win": win,
                })
                quotes_by[(d, label)] = quotes
    return rows, errs, feats, quotes_by


# ------------------------------------------------------------------- stats

def boot_mean_ci(xs: list[float], n_boot: int = 10000, seed: int = 11) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(sum(rng.choices(xs, k=n)) / n for _ in range(n_boot))
    return means[int(0.025 * n_boot)], means[int(0.975 * n_boot) - 1]


def boot_total_ci(by_day: dict, n_boot: int = 10000, seed: int = 7) -> tuple[float, float]:
    """Bootstrap whole days (pooled snapshots of the same day stay together)."""
    rng = random.Random(seed)
    vals = list(by_day.values())
    n = len(vals)
    sums = sorted(sum(rng.choices(vals, k=n)) for _ in range(n_boot))
    return sums[int(0.025 * n_boot)], sums[int(0.975 * n_boot) - 1]


def compare(rows: list[dict], model: str, snapshot: str | None, per: str | None) -> dict | None:
    sel = [r for r in rows if r["model"] == model and (snapshot is None or r["snapshot"] == snapshot)
           and (per is None or r["period"] == per)]
    if not sel:
        return None
    out = {"n": len(sel), "days": len({r["market_date"] for r in sel})}
    for k in ("brier", "logloss"):
        # pool snapshots per day so the bootstrap resamples whole days
        by_day = defaultdict(list)
        for r in sel:
            by_day[r["market_date"]].append(r[f"{k}_model"] - r[f"{k}_market"])
        day_means = [statistics.fmean(v) for v in by_day.values()]
        out[f"{k}_model"] = statistics.fmean(r[f"{k}_model"] for r in sel)
        out[f"{k}_market"] = statistics.fmean(r[f"{k}_market"] for r in sel)
        out[f"{k}_diff"] = out[f"{k}_model"] - out[f"{k}_market"]
        out[f"{k}_ci"] = boot_mean_ci(day_means)
    return out


def forecast_accuracy(errs, feats, model: str, snapshot: str) -> dict:
    e = list(errs[(model, snapshot)].values())
    return {"n": len(e), "bias": statistics.fmean(e), "mae": statistics.fmean(abs(x) for x in e),
            "sd": statistics.stdev(e)}


def coverage(rows: list[dict], model: str, level: float = 0.8) -> float:
    """Share of settled highs inside the model's central `level` interval (should be ~level).

    Uses the mid-PIT of the whole-degree high, (F(h + 0.5) + F(h - 0.5)) / 2.
    """
    lo_q, hi_q = (1 - level) / 2, (1 + level) / 2
    sel = [r for r in rows if r["model"] == model and r["settled_high"] != ""]
    hits = 0
    for r in sel:
        h, mu, s = float(r["settled_high"]), r["feature_f"] + r["bias_f"], r["sigma_f"]
        u = (phi((h + 0.5 - mu) / s) + phi((h - 0.5 - mu) / s)) / 2
        hits += lo_q <= u <= hi_q
    return hits / len(sel)


# ---------------------------------------------------------------- backtest

def backtest(rows: list[dict], days, quotes_by) -> list[dict]:
    trades = []
    for r in rows:
        if r["model"] != PRIMARY:
            continue
        d = date.fromisoformat(r["market_date"])
        for m, p, q in zip(days[d], r["_p_model"], quotes_by[(d, r["snapshot"])]):
            won_yes = m["result"] == "yes"
            cands = []
            if q["ask"] < 1:
                price = q["ask"]
                fee = taker_fee(price, 1, FEE_RULE)
                cands.append(("YES", price, fee, Decimal(str(p)) - price, won_yes))
            if q["bid"] > 0:
                price = 1 - q["bid"]
                fee = taker_fee(price, 1, FEE_RULE)
                cands.append(("NO", price, fee, Decimal(str(1 - p)) - price, not won_yes))
            for side, price, fee, edge, won in cands:
                if edge > fee + EDGE:
                    trades.append({
                        "market_date": r["market_date"], "period": r["period"], "snapshot": r["snapshot"],
                        "ticker": m["ticker"], "yes_sub_title": m["yes_sub_title"], "side": side,
                        "p_model": round(p, 4), "yes_bid": str(q["bid"]), "yes_ask": str(q["ask"]),
                        "price": str(price), "fee": str(fee), "edge": str(edge.quantize(Decimal("0.0001"))),
                        "result": m["result"], "pnl": str((1 if won else 0) - price - fee),
                    })
    return trades


def summarize_trades(trades: list[dict]) -> dict:
    pnl = [Decimal(t["pnl"]) for t in trades]
    cap = sum((Decimal(t["price"]) + Decimal(t["fee"]) for t in trades), Decimal(0))
    by_day = defaultdict(float)
    for t, p in zip(trades, pnl):
        by_day[t["market_date"]] += float(p)
    total = sum(pnl, Decimal(0))
    return {"trades": len(trades), "won": sum(p > 0 for p in pnl), "pnl": float(total),
            "roc": float(total / cap) if cap else math.nan, "days": len(by_day),
            "ci": boot_total_ci(by_day) if by_day else (math.nan, math.nan)}


# -------------------------------------------------------------------- main

def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--markets", type=Path, required=True)
    ap.add_argument("--candles", type=Path, required=True)
    ap.add_argument("--forecasts", type=Path, required=True)
    ap.add_argument("--cli", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, default=Path("data"))
    args = ap.parse_args(argv)

    days = load_markets(args.markets)
    candles = load_candles(args.candles)
    fc = load_forecasts(args.forecasts)
    cli = {r["valid"]: r for r in json.loads(args.cli.read_text(encoding="utf-8"))}
    highs = settled_highs(days, cli)
    print(f"market days {len(days)}, settled highs {len(highs)} "
          f"({sum(1 for ms in days.values() if not any(m['expiration_value'] for m in ms))} from NWS CLI)")

    rows, errs, feats, quotes_by = build(days, candles, fc, highs)
    _write(args.out_dir / "forecast_model_scores.csv", SCORE_COLUMNS, rows)

    print("\n=== Forecast error (settled high - feature), all days with a forecast")
    print("  model    snapshot        n   bias    MAE    SD")
    for model in MODELS:
        for s in SNAPS:
            a = forecast_accuracy(errs, feats, model, s)
            print(f"  {MODEL_LABEL[model]:8} {s:13} {a['n']:4} {a['bias']:+6.2f} {a['mae']:6.2f} {a['sd']:5.2f}")

    print("\n=== Interval coverage of the walk-forward model (scored rows)")
    for model in MODELS:
        print(f"  {MODEL_LABEL[model]:8} 50%: {coverage(rows, model, 0.5):.1%}   80%: {coverage(rows, model, 0.8):.1%}")

    print("\n=== Model vs market (lower is better; diff = model - market, day bootstrap 95% CI)")
    print("  model    snapshot      period   n   Brier mdl  mkt   diff [CI]              "
          "LogLoss mdl  mkt   diff [CI]")
    gate = None
    for model in MODELS:
        for s in SNAPS + [None]:
            for per in ("NWS", "TWC", None):
                c = compare(rows, model, s, per)
                if c is None:
                    continue
                print(f"  {MODEL_LABEL[model]:8} {s or 'ALL':13} {per or 'ALL':4} {c['n']:5}  "
                      f"{c['brier_model']:.4f} {c['brier_market']:.4f} {c['brier_diff']:+.4f} "
                      f"[{c['brier_ci'][0]:+.4f}, {c['brier_ci'][1]:+.4f}]   "
                      f"{c['logloss_model']:.4f} {c['logloss_market']:.4f} {c['logloss_diff']:+.4f} "
                      f"[{c['logloss_ci'][0]:+.4f}, {c['logloss_ci'][1]:+.4f}]")
                if model == PRIMARY and s is None and per is None:
                    gate = c
        print()

    passed = gate["brier_diff"] < 0 and gate["logloss_diff"] < 0
    print(f"GATE ({MODEL_LABEL[PRIMARY]}, all snapshots and periods): Brier diff {gate['brier_diff']:+.4f}, "
          f"log loss diff {gate['logloss_diff']:+.4f} -> "
          + ("model MORE accurate than market; running backtest" if passed
             else "model NOT more accurate than market; no backtest"))
    if not passed:
        return 0

    trades = backtest(rows, days, quotes_by)
    _write(args.out_dir / "forecast_model_trades.csv", TRADE_COLUMNS, trades)
    print("\n=== Backtest: 1 contract when edge > fee + 2c ($0.0001 fee rule); bootstrap by day")
    print("  snapshot      period  trades   won    P&L $     RoC    95% CI")
    for s in SNAPS + [None]:
        for per in ("NWS", "TWC", None):
            sel = [t for t in trades if (s is None or t["snapshot"] == s) and (per is None or t["period"] == per)]
            if not sel:
                continue
            x = summarize_trades(sel)
            print(f"  {s or 'ALL':13} {per or 'ALL':5} {x['trades']:6} {x['won'] / x['trades']:6.1%} "
                  f"{x['pnl']:+8.2f} {x['roc']:+7.2%}  [{x['ci'][0]:+.2f}, {x['ci'][1]:+.2f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
