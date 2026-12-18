"""How AAA's daily change relates to wholesale price changes over the previous 1-14 days.

Descriptive only, no trading. Inputs: data/gas/aaa_daily.csv (Kalshi's settled
AAA values, from gas_history) and data/gas/eia_spot_daily.csv (from eia).

Definitions (calendar days; dollars per gallon, WTI ÷ 42):
  dAAA(D)    = AAA(D) - AAA(D-1), only where both prints exist.
  W(t)       = latest EIA close dated on or before t (so weekends and holidays
               carry Friday's close forward). Undefined after EIA's last posted
               date, so unposted days aren't mistaken for "no change".
  window k   : W(D-1) - W(D-1-k), the wholesale move over the k days ending
               the day before D. Uses nothing from day D itself.
  lag j      : W(D-j) - W(D-j-1), the one-day move j days back.
  lag 0      : W(D) - W(D-1), same day. Reference only: it isn't known when
               the daily market trades (it closes 23:59 ET on D-1), and EIA
               releases prices weekly.

For each, report n, the correlation with dAAA, the OLS slope (cents of AAA per
cent of wholesale) and R². Correlation intervals come from a moving-block
bootstrap (14-day blocks) because daily changes are autocorrelated.

Also: a distributed-lag regression of dAAA on lags 1-14 together (total
pass-through and R²), alone and on top of AAA's own previous change; an up/down split of the window slopes ("rockets and
feathers"), and AAA's own previous change as a baseline.

    python -m kalshi_weather.gas_wholesale
"""

from __future__ import annotations

import argparse
import bisect
import csv
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from kalshi_weather.eia import load_wide

MAX_K = 14
BLOCK = 14
BOOT = 1000
SEED = 20261218
NAMES = ["nyh_conv_gas", "usgc_conv_gas", "wti", "la_rbob"]

COLUMNS = ["wholesale", "kind", "k", "n", "corr", "corr_ci95_low", "corr_ci95_high",
           "slope", "r2", "slope_up", "slope_down", "n_up", "n_down"]


# ------------------------------------------------------------------ basics

def load_aaa(path: Path) -> dict[date, float]:
    out = {}
    with Path(path).open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["aaa_value"]:
                out[date.fromisoformat(r["date"])] = float(r["aaa_value"])
    return out


def daily_changes(aaa: dict[date, float]) -> dict[date, float]:
    return {d: v - aaa[d - timedelta(days=1)] for d, v in aaa.items() if d - timedelta(days=1) in aaa}


class AsOf:
    """W(t): the latest value dated on or before t."""

    def __init__(self, series: dict[str, float]):
        items = sorted((date.fromisoformat(d), v) for d, v in series.items())
        self.dates = [d for d, _ in items]
        self.vals = [v for _, v in items]

    def __call__(self, t: date) -> float | None:
        if not self.dates or t > self.dates[-1]:
            return None
        i = bisect.bisect_right(self.dates, t) - 1
        return self.vals[i] if i >= 0 else None

    def move(self, end: date, days: int) -> float | None:
        a, b = self(end), self(end - timedelta(days=days))
        return None if a is None or b is None else a - b


def window(w: AsOf, d: date, k: int) -> float | None:
    return w.move(d - timedelta(days=1), k)


def lag(w: AsOf, d: date, j: int) -> float | None:
    return w.move(d - timedelta(days=j), 1)


def corr(xs, ys) -> float:
    n = len(xs)
    if n < 3:
        return math.nan
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else math.nan


def ols(X: list[list[float]], y: list[float]) -> tuple[list[float], float]:
    """Coefficients (intercept first) and R² for y = a + X b, by normal equations."""
    rows = [[1.0] + list(x) for x in X]
    p = len(rows[0])
    A = [[sum(r[i] * r[j] for r in rows) for j in range(p)] for i in range(p)]
    bvec = [sum(r[i] * yy for r, yy in zip(rows, y)) for i in range(p)]
    M = [A[i] + [bvec[i]] for i in range(p)]  # Gauss-Jordan with partial pivoting
    for c in range(p):
        piv = max(range(c, p), key=lambda r: abs(M[r][c]))
        if abs(M[piv][c]) < 1e-15:
            return [math.nan] * p, math.nan
        M[c], M[piv] = M[piv], M[c]
        for r in range(p):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
    coef = [M[i][p] / M[i][i] for i in range(p)]
    fit = [sum(c * v for c, v in zip(coef, r)) for r in rows]
    my = sum(y) / len(y)
    sst = sum((yy - my) ** 2 for yy in y)
    sse = sum((yy - f) ** 2 for yy, f in zip(y, fit))
    return coef, (1 - sse / sst) if sst > 0 else math.nan


def adj_r2(r2: float, n: int, p: int) -> float:
    return 1 - (1 - r2) * (n - 1) / (n - p - 1) if n > p + 1 else math.nan


def block_boot_corr(xs, ys, boot=BOOT, block=BLOCK, seed=SEED) -> tuple[float, float]:
    n = len(xs)
    if n < 2 * block:
        return math.nan, math.nan
    rng = random.Random(seed)
    starts = range(n - block + 1)
    out = []
    for _ in range(boot):
        idx = []
        while len(idx) < n:
            s = rng.choice(starts)
            idx.extend(range(s, s + block))
        idx = idx[:n]
        c = corr([xs[i] for i in idx], [ys[i] for i in idx])
        if not math.isnan(c):
            out.append(c)
    out.sort()
    return out[int(0.025 * len(out))], out[int(0.975 * len(out)) - 1]


# --------------------------------------------------------------- analysis

def pairs(dA: dict[date, float], f) -> tuple[list[date], list[float], list[float]]:
    ds, xs, ys = [], [], []
    for d in sorted(dA):
        x = f(d)
        if x is not None:
            ds.append(d); xs.append(x); ys.append(dA[d])
    return ds, xs, ys


def stat_row(name, kind, k, xs, ys, boot=BOOT) -> dict:
    c = corr(xs, ys)
    lo, hi = block_boot_corr(xs, ys, boot=boot)
    (a, b), r2 = ols([[x] for x in xs], ys)
    up = [[max(x, 0.0), min(x, 0.0)] for x in xs]
    coef, _ = ols(up, ys) if any(x > 0 for x in xs) and any(x < 0 for x in xs) else ([math.nan] * 3, 0)
    return {"wholesale": name, "kind": kind, "k": k, "n": len(xs), "corr": round(c, 4),
            "corr_ci95_low": round(lo, 4), "corr_ci95_high": round(hi, 4),
            "slope": round(b, 4), "r2": round(r2, 4),
            "slope_up": round(coef[1], 4), "slope_down": round(coef[2], 4),
            "n_up": sum(x > 0 for x in xs), "n_down": sum(x < 0 for x in xs)}


def analyse(aaa: dict[date, float], wide: dict[str, dict[str, float]], names=NAMES, boot=BOOT):
    dA = daily_changes(aaa)
    rows, dl = [], []
    # Baseline: AAA's own previous daily change.
    _, xs, ys = pairs(dA, lambda d: dA.get(d - timedelta(days=1)))
    rows.append(stat_row("aaa_self", "own lag 1", 1, xs, ys, boot))
    for name in names:
        if name not in wide:
            continue
        w = AsOf(wide[name])
        _, xs, ys = pairs(dA, lambda d: lag(w, d, 0))
        rows.append(stat_row(name, "lag", 0, xs, ys, boot))
        for k in range(1, MAX_K + 1):
            _, xs, ys = pairs(dA, lambda d, k=k: window(w, d, k))
            rows.append(stat_row(name, "window", k, xs, ys, boot))
        for j in range(1, MAX_K + 1):
            _, xs, ys = pairs(dA, lambda d, j=j: lag(w, d, j))
            rows.append(stat_row(name, "lag", j, xs, ys, boot))
        # Distributed lag: dAAA on lags 1..14 jointly.
        X, Y, own = [], [], []
        for d in sorted(dA):
            v = [lag(w, d, j) for j in range(1, MAX_K + 1)]
            prev = dA.get(d - timedelta(days=1))
            if prev is not None and all(x is not None for x in v):
                X.append(v); Y.append(dA[d]); own.append([prev])
        coef, r2 = ols(X, Y)
        _, r2_own = ols(own, Y)
        _, r2_both = ols([o + x for o, x in zip(own, X)], Y)
        n = len(Y)
        dl.append({"wholesale": name, "n": n, "r2": round(r2, 4),
                   "adj_r2": round(adj_r2(r2, n, MAX_K), 4),
                   "adj_r2_own": round(adj_r2(r2_own, n, 1), 4),
                   "adj_r2_both": round(adj_r2(r2_both, n, MAX_K + 1), 4),
                   "total_passthrough": round(sum(coef[1:]), 4),
                   "coefs": [round(c, 4) for c in coef[1:]]})
    return rows, dl, dA


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--aaa", type=Path, default=Path("data/gas/aaa_daily.csv"))
    ap.add_argument("--eia", type=Path, default=Path("data/gas/eia_spot_daily.csv"))
    ap.add_argument("--out", type=Path, default=Path("data/gas/gas_wholesale_lags.csv"))
    args = ap.parse_args(argv)

    aaa = load_aaa(args.aaa)
    wide = load_wide(args.eia)
    rows, dl, dA = analyse(aaa, wide)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)

    ds = sorted(dA)
    vals = [dA[d] * 100 for d in ds]
    print(f"AAA daily changes: {len(ds)} days, {ds[0]} .. {ds[-1]}; mean {sum(vals)/len(vals):+.2f}c, "
          f"mean |change| {sum(abs(v) for v in vals)/len(vals):.2f}c, "
          f"up {sum(v > 0 for v in vals)}, down {sum(v < 0 for v in vals)}, flat {sum(v == 0 for v in vals)}")
    b = rows[0]
    print(f"Baseline, AAA own previous change: corr {b['corr']:+.3f} [{b['corr_ci95_low']:+.3f}, "
          f"{b['corr_ci95_high']:+.3f}], R² {b['r2']:.3f}, n {b['n']}")
    for name in NAMES:
        sub = [r for r in rows if r["wholesale"] == name]
        if not sub:
            continue
        print(f"\n== {name} ==\n  kind    k    n    corr  [block 95%]       slope   R²    up/down slopes")
        for r in sub:
            print(f"  {r['kind']:6} {r['k']:2} {r['n']:4}  {r['corr']:+.3f} [{r['corr_ci95_low']:+.3f},"
                  f"{r['corr_ci95_high']:+.3f}]  {r['slope']:+.3f}  {r['r2']:.3f}  "
                  f"{r['slope_up']:+.3f}/{r['slope_down']:+.3f}")
    print("\nDistributed lag, dAAA on wholesale lags 1-14 jointly:")
    for d in dl:
        print(f"  {d['wholesale']:14} n {d['n']}  R² {d['r2']:.3f}  adj R²: wholesale {d['adj_r2']:.3f}, "
              f"own lag only {d['adj_r2_own']:.3f}, both {d['adj_r2_both']:.3f}  total pass-through {d['total_passthrough']:+.3f}")
        print(f"     coefs: {d['coefs']}")
    print(f"\n-> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
