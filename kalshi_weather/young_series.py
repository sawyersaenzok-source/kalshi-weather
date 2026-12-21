"""Do new series start out mispriced? Which generic rule holds across families in a unit's first 90 days?

EXPLORATORY (2026-12-21), to choose the rule for a proposed forward test; nothing here is locked.
Saved data only, no downloads. Paper only.

  Units      what gets listed: each mention series (sections 15 and 19 data; earnings by company),
             census series, gas series, weather city series, TSA series. Age = market date minus
             first listing (edge_age's rules, including its censoring of units first seen near the
             start of a family's saved window).
  Young      age under 90 days, age known.
  Quotes     each family's existing snapshots.
  Rules      three generic ones, all from earlier sections, none fitted here:
               R1 NO at 1 - bid on every tradable quote (midpoint 10-90c, spread 10c or less)
               R2 NO at 1 - bid when the YES ask is under 10c and the bid is above 0 (the longshot rule)
               R3 YES at the ask on every tradable quote (R1's mirror)
             Net of the taker fee. Also y = midpoint - settled YES on tradable quotes (no costs).
  Across     equal weight per family (families with 5+ young units); 95% interval from resampling
             families, which is the "new market type" unit. Also the share of families above zero.
  Size       series needed for a forward test of R1 and of y: 95% lower bound above zero at 70% and 80% power,
             for a true edge of 1c, 2c and 3c (normal approximation from the unit-resampled interval).

    python -m kalshi_weather.young_series
"""

from __future__ import annotations

import math
import random
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

YOUNG = 90
MIN_UNITS = 5


def fee(p):
    from kalshi_weather.earnings_analysis import fee as f
    return f(p)


def rows_for(name: str) -> list[dict]:
    """[{family, unit, cluster, bid, ask, win}] for young quotes, with age known."""
    from kalshi_weather import edge_age as E
    if name == "mentions":
        from datetime import date
        from kalshi_weather.mention_analysis import build, load
        markets, ms, first = load()
        rows, _ = build(markets, ms)
        return [{"family": "mention " + r["family"], "unit": r["series"], "cluster": r["event"],
                 "bid": r["bid"], "ask": r["ask"], "win": r["win"]}
                for r in rows if (date.fromisoformat(r["date"]) - first[r["series"]]).days < YOUNG]
    if name == "earnings":
        rows, first, _ = E.load_earnings()
    else:
        rows, first = {"weather": E.load_weather, "gas": E.load_gas, "tsa": E.load_tsa, "census": E.load_census}[name]()
    fam = rows[0]["family"] if rows else name
    E.add_age(rows, first, fam)
    return [{"family": fam if fam != "earnings" else "mention earnings", "unit": r["unit"], "cluster": r["cluster"],
             "bid": r["bid"], "ask": r["ask"], "win": r["win"]}
            for r in rows if r["age"] < YOUNG and not r["censored"]]


def tradable(r) -> bool:
    return (r["bid"] > 0 and r["ask"] < 1 and 0.1 <= round((r["bid"] + r["ask"]) / 2, 6) < 0.9
            and round(r["ask"] - r["bid"], 6) <= 0.10)


RULES = {
    "R1 NO, tradable": (tradable, lambda r: r["bid"] - r["win"] - fee(1 - r["bid"])),
    "R2 NO, ask < 10c": (lambda r: 0 < r["bid"] and r["ask"] < 0.10, lambda r: r["bid"] - r["win"] - fee(1 - r["bid"])),
    "R3 YES, tradable": (tradable, lambda r: r["win"] - r["ask"] - fee(r["ask"])),
    "y, tradable (no costs)": (tradable, lambda r: (r["bid"] + r["ask"]) / 2 - r["win"]),
}


def boot(vals, n=2000, seed=1):
    """vals: [(count, total)] -> (mean, lo, hi) resampling the items."""
    rng = random.Random(seed)
    s = sorted(sum(t for _, t in p) / sum(c for c, _ in p) for p in (rng.choices(vals, k=len(vals)) for _ in range(n)))
    return sum(t for _, t in vals) / sum(c for c, _ in vals), s[int(.025 * n)], s[int(.975 * n) - 1]


def needed(units, truth, z_power):
    """Units for a 95% lower bound above zero at the given power (normal approximation, unit-level SE)."""
    m, lo, hi = boot(units)
    se = (hi - lo) / (2 * 1.96)
    return math.ceil(len(units) * (se * (1.96 + z_power) / truth) ** 2)


def main() -> int:
    with ProcessPoolExecutor(3) as ex:
        rows = [r for rs in ex.map(rows_for, ("mentions", "earnings", "census", "weather", "gas", "tsa")) for r in rs]
    fams = sorted({r["family"] for r in rows})
    for rule, (keep, pnl) in RULES.items():
        print(f"\n{rule}: cents per contract, young quotes (first {YOUNG} days)")
        means = {}
        for f in fams:
            g = [r for r in rows if r["family"] == f and keep(r)]
            units = {r["unit"] for r in g}
            by = defaultdict(lambda: [0, 0.0])
            for r in g:
                by[r["cluster"]][0] += 1
                by[r["cluster"]][1] += pnl(r)
            if len(units) < MIN_UNITS:
                print(f"  {f:28} units {len(units):3}  (too few)")
                continue
            m, lo, hi = boot(list(by.values()))
            means[f] = m
            print(f"  {f:28} units {len(units):3} quotes {len(g):6} clusters {len(by):5}  "
                  f"{100*m:+6.1f} [{100*lo:+6.1f}, {100*hi:+6.1f}]")
        v = list(means.values())
        rng = random.Random(2)
        s = sorted(sum(x) / len(x) for x in (rng.choices(v, k=len(v)) for _ in range(4000)))
        print(f"  ACROSS {len(v)} families, equal weight: {100*sum(v)/len(v):+.1f} [{100*s[100]:+.1f}, {100*s[3899]:+.1f}]; "
              f"above zero in {sum(x > 0 for x in v)}/{len(v)}")
    for rule in ("R1 NO, tradable", "y, tradable (no costs)"):
        keep, pnl = RULES[rule]
        by = defaultdict(lambda: [0, 0.0])
        for r in rows:
            if keep(r):
                by[(r["family"], r["unit"])][0] += 1
                by[(r["family"], r["unit"])][1] += pnl(r)
        units = list(by.values())
        m, lo, hi = boot(units)
        print(f"\n{rule} by young unit: {len(units)} units; unit-resampled mean {100*m:+.1f} [{100*lo:+.1f}, {100*hi:+.1f}]")
        for truth in (0.01, 0.02, 0.03, 0.04):
            print(f"  series needed for a true {100*truth:.0f}c: 70% power {needed(units, truth, 0.524)}, "
                  f"80% power {needed(units, truth, 0.842)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
