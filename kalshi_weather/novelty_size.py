"""Size the new-series test on saved data: new series' first-90-day gap MINUS established series' gap.

EXPLORATORY sizing (2026-12-21) for the proposed watcher test; nothing here is locked. Saved data only.

  Gap        y = midpoint - settled YES, on tradable quotes (midpoint 10-90c, spread 10c or less), each
             family's existing snapshots (as young_series.py and edge_age.py).
  New        a unit (series; company for earnings) in its first 90 days, age known (edge_age censoring).
             Needs 3+ tradable quotes.
  Established  units 120+ days old at the quote (section 18's rule; a censored unit counts once its lower
             bound reaches 120).
  Per new unit  d = its mean y minus the mean y of established quotes in the same family dated inside
             its 90-day window. Fewer than 20 such quotes: all families' established quotes instead.
             No established quotes at all in the window: the unit is dropped.
  Measure    equal-weight mean of d over new units. Interval: 2,000 resamples of family x launch-month
             groups (units launched together share their comparison). Quote-weighted mean shown too.
  Size       new series for a 95% lower bound above zero, at 70% and 80% power, for true 2-4c
             (normal approximation; SE scaled from the observed units).

    python -m kalshi_weather.novelty_size
"""

from __future__ import annotations

import math
import random
import sys
from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta

from kalshi_weather.young_series import tradable

NEW, OLD, MIN_Q, MIN_EST = 90, 120, 3, 20


def rows_for(name: str) -> list[dict]:
    """Tradable quotes with family, unit, date, age, censored, y."""
    from kalshi_weather import edge_age as E
    if name == "mentions":
        from kalshi_weather.mention_analysis import build, load
        markets, ms, first = load()
        rows, _ = build(markets, ms)
        out = [{"family": "mention " + r["family"], "unit": r["series"], "date": r["date"], "first": first[r["series"]],
                "censored": False, "bid": r["bid"], "ask": r["ask"], "win": r["win"]} for r in rows]
    else:
        if name == "earnings":
            rows, first, _ = E.load_earnings()
        else:
            rows, first = {"weather": E.load_weather, "gas": E.load_gas, "tsa": E.load_tsa, "census": E.load_census}[name]()
        fam = rows[0]["family"] if rows else name
        E.add_age(rows, first, fam)
        out = [{"family": "mention earnings" if fam == "earnings" else fam, "unit": r["unit"], "date": r["date"],
                "first": first[r["unit"]], "censored": r["censored"], "bid": r["bid"], "ask": r["ask"], "win": r["win"]}
               for r in rows]
    res = []
    for r in out:
        if tradable(r):
            r["age"] = (date.fromisoformat(r["date"]) - r["first"]).days
            r["y"] = (r["bid"] + r["ask"]) / 2 - r["win"]
            res.append(r)
    return res


class Est:
    """Established quotes by family, sorted by date, with prefix sums for window means."""
    def __init__(self, rows):
        self.d, self.c = {}, {}
        groups = defaultdict(list)
        for r in rows:
            if r["age"] >= OLD:
                groups[r["family"]].append((r["date"], r["y"]))
                groups["*"].append((r["date"], r["y"]))
        for f, v in groups.items():
            v.sort()
            self.d[f] = [x for x, _ in v]
            acc = [0.0]
            for _, y in v:
                acc.append(acc[-1] + y)
            self.c[f] = acc

    def window(self, f, lo, hi):
        if f not in self.d:
            return 0, 0.0
        i, j = bisect_left(self.d[f], lo), bisect_left(self.d[f], hi)
        return j - i, self.c[f][j] - self.c[f][i]


def units(rows):
    est = Est(rows)
    by = defaultdict(list)
    for r in rows:
        if r["age"] < NEW and not r["censored"]:
            by[(r["family"], r["unit"])].append(r)
    out, fallback, dropped = [], 0, 0
    for (f, u), rs in by.items():
        if len(rs) < MIN_Q:
            continue
        first = rs[0]["first"]
        lo, hi = first.isoformat(), (first + timedelta(days=NEW)).isoformat()
        n, s = est.window(f, lo, hi)
        if n < MIN_EST:
            n, s = est.window("*", lo, hi)
            fallback += 1
        if n == 0:
            dropped += 1
            continue
        y = sum(r["y"] for r in rs) / len(rs)
        out.append({"family": f, "unit": u, "group": f"{f}|{first.isoformat()[:7]}", "n": len(rs), "y": y,
                    "est": s / n, "d": y - s / n})
    return out, fallback, dropped


def boot_groups(us, weight, n=2000, seed=1):
    g = defaultdict(list)
    for u in us:
        g[u["group"]].append(u)
    groups = list(g.values())
    def mean(sel):
        w = [weight(u) for grp in sel for u in grp]
        return sum(wi * u["d"] for wi, u in zip(w, (u for grp in sel for u in grp))) / sum(w)
    rng = random.Random(seed)
    s = sorted(mean(rng.choices(groups, k=len(groups))) for _ in range(n))
    return mean(groups), s[int(.025 * n)], s[int(.975 * n) - 1], len(groups)


def needed(n_obs, lo, hi, truth, z):
    se = (hi - lo) / (2 * 1.96)
    return math.ceil(n_obs * (se * (1.96 + z) / truth) ** 2)


def main() -> int:
    with ProcessPoolExecutor(3) as ex:
        rows = [r for rs in ex.map(rows_for, ("mentions", "earnings", "census", "weather", "gas", "tsa")) for r in rs]
    us, fallback, dropped = units(rows)
    print(f"new units with {MIN_Q}+ quotes: {len(us)} (comparison from all families: {fallback}; dropped, none: {dropped})")
    fams = sorted({u["family"] for u in us})
    for f in fams:
        g = [u for u in us if u["family"] == f]
        print(f"  {f:26} units {len(g):3}  new y {100*sum(u['y'] for u in g)/len(g):+6.1f}  "
              f"established {100*sum(u['est'] for u in g)/len(g):+6.1f}  d {100*sum(u['d'] for u in g)/len(g):+6.1f}")
    for label, w in (("PRIMARY equal weight", lambda u: 1.0), ("quote-weighted", lambda u: u["n"])):
        m, lo, hi, k = boot_groups(us, w)
        print(f"\n{label}: d = {100*m:+.1f} [{100*lo:+.1f}, {100*hi:+.1f}] over {len(us)} units in {k} groups")
        for truth in (0.02, 0.03, 0.04):
            print(f"  new series needed for a true {100*truth:.0f}c: 70% power {needed(len(us), lo, hi, truth, 0.524)}, "
                  f"80% power {needed(len(us), lo, hi, truth, 0.842)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
