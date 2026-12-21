"""Did edges fade with a market's age (novelty) or with the calendar (Kalshi got efficient in 2026)?

Uses only data already saved: 24 weather cities, AAA gas, the scouting census sample, earnings
mentions and TSA. No downloads. GPU markets are left out (closed; their gap was one rally).

Settings fixed 2026-12-21 and committed before any result; only cell counts (--counts) were seen first.

  Unit       what gets "listed": the company (earnings), the city series (weather), the series
             (gas, TSA, census). First listing = earliest open_time of any of its saved markets.
  Censoring  a unit first seen within 30 days of the start of its family's saved window may be
             older than it looks. Its age is then only a lower bound: it counts as old once
             that bound reaches the threshold, and is dropped before that ("age unknown").
  Age        market date (call date for earnings) minus first listing.
  Cells      young = under 120 days old, old = 120 or more. early = market date before
             2026-07-01, late = from then on. A cell needs 20 clusters to be used.
  Edge       y = midpoint - settled YES, in cents, on tradable quotes (midpoint 10-90c, spread
             10c or less) at each family's existing snapshots. Positive = YES overpriced, which is the
             direction of every edge found except GPU. No fees, so it measures mispricing, not profit.
  Fade       young-early minus old-late: both stories predict it is positive.
  DECIDER    D = old-early minus young-late. Calendar predicts D > 0 (the old units still
             had the edge before July; new ones listed later never got it). Novelty predicts D < 0.
             D equals the calendar effect minus the age effect, averaged over the 2x2 table.
  Verdict    per family: "calendar" / "novelty" if D's 95% interval excludes zero both when
             resampling clusters and when resampling ISO weeks; otherwise "can't tell". If a
             cell is missing: "can't be tested". Across families: the equal-weight mean of D
             over the families that have both cells, same rule.
  Clusters   the call (earnings), else family candidate + market date. 2,000 resamples.
  Secondary  (a) the same table for the other edges found: YES asks under 10c (ask - settled YES),
             Check B's locked rule (net P&L), Check A's YES-selling makers (contract-weighted);
             (b) thresholds of 90 and 180 days, and cut dates 2026-06-01 and 2026-08-01;
             (c) earnings only: y on age and calendar date together (least squares, per 90 days);
             (d) earnings: a table of y by age and calendar quarter;
             (e) each known edge before and from 2026-07-01, to check that it did fade then.
  Limit      age = calendar date - listing date. If units listed later simply differ from units
             listed earlier, no split of this data can separate that from age or calendar effects.

    python -m kalshi_weather.edge_age --counts
    python -m kalshi_weather.edge_age
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from kalshi_weather import earnings_8k, earnings_analysis, earnings_trades, gas_calibration, scout_calibration, tsa_model
from kalshi_weather.calibration import price_at
from kalshi_weather.calibration import take_snapshots as weather_snapshots
from kalshi_weather.city_compare import CITIES, ET
from kalshi_weather.earnings_analysis import fee
from kalshi_weather.history import market_date, parse_ts
from kalshi_weather.scout_candidates import CANDIDATES
from kalshi_weather.series_scan import OUT as SCAN, series_of

YOUNG, CUT, MIN_CLUSTERS, CENSOR = 120, "2026-07-01", 20, 30
BOOT, SEED = 2000, 20261221
CELLS = ("YE", "OE", "YL", "OL")
WINDOW = {"weather": "2026-06-18", "weather NYC": "2025-12-18", "gas": "2025-12-18", "tsa": "2024-01-01",
          "census": "2026-06-19", "earnings": "2024-01-01"}


def day(s) -> date:
    return date.fromisoformat(str(s)[:10])


def quote_row(family, unit, d, snap, bid, ask, win, cluster=None) -> dict:
    return {"family": family, "unit": unit, "date": str(d)[:10], "snap": snap, "bid": bid, "ask": ask, "win": win,
            "mid": (bid + ask) / 2, "cluster": cluster or f"{family}|{str(d)[:10]}", "w": 1.0}


# ---------------------------------------------------------------- loaders: (rows, {unit: first open date})

def load_weather():
    rows, first = [], {}
    paths = [("weather", s, Path(v["markets_csv"].replace("\\", "/")), Path(v["candles_csv"].replace("\\", "/")))
             for s, v in json.loads(Path("data/cities/manifest.json").read_text()).items()]
    paths = [p for p in paths if p[1] != "KXHIGHNY"]  # the longer NYC file covers these days too
    paths.append(("weather", "KXHIGHNY", Path("data/kxhighny_20251218_20261218_markets.csv"),
                  Path("data/kxhighny_20251218_20261218_candles_1h.csv")))
    for fam, s, mp, cp in paths:
        with mp.open(encoding="utf-8") as f:
            markets = [m for m in csv.DictReader(f) if m["result"] in ("yes", "no")]
        asks, bids = defaultdict(list), defaultdict(list)
        with cp.open(encoding="utf-8") as f:
            for c in csv.DictReader(f):
                t = int(c["end_period_ts"])
                asks[c["ticker"]].append((t, c["yes_ask_close"]))
                bids[c["ticker"]].append((t, c["yes_bid_close"]))
        first[s] = min(day(m["open_time"]) for m in markets)
        for r, status in weather_snapshots(markets, asks, CITIES.get(s, ("", ET))[1]):
            if status != "ok":
                continue
            b = price_at(bids[r["ticker"]], datetime.fromisoformat(r["snapshot_utc"].replace("Z", "+00:00")))
            rows.append(quote_row(fam, s, r["market_date"], r["snapshot"], float(b[1]) if b and b[1] else 0.0,
                                  float(r["yes_ask"]), int(r["result"] == "yes")))
    return rows, first


def load_gas():
    markets, asks, bids = gas_calibration.load(Path("data/gas/manifest.json"))
    first = {}
    for m in markets:
        first[m["series"]] = min(first.get(m["series"], date.max), day(m["open_time"]))
    rows = [quote_row("gas", r["series"], r["market_date"], r["snapshot"], float(r["yes_bid"] or 0), float(r["yes_ask"]),
                      int(r["result"] == "yes"))
            for r, st in gas_calibration.take_snapshots(markets, asks, bids) if st == "ok"]
    return rows, first


def load_tsa():
    rows, first = [], {}
    for kind, ms in tsa_model.load_markets().items():
        unit = "KXTSAW" if kind == "W" else "KXTSAD"
        first[unit] = min(day(m["open_time"]) for m in ms)
        for (d, snap), qs in tsa_model.quotes(kind, ms).items():
            rows += [quote_row("tsa", unit, d, str(snap), q["bid"], q["ask"], q["y"]) for q in qs if q["ask"] < 1]
    return rows, first


def load_census():
    """Scouting sample. TSA is left out (it has its own family)."""
    import gzip
    known = {s["ticker"] for s in json.loads((SCAN / "series.json").read_text(encoding="utf-8"))}
    cands = [c for c in CANDIDATES if not c["id"].startswith("tsa_")]
    first: dict[str, date] = {}
    for m in scout_calibration.load_census_markets({s for c in cands for s in c["series"]}, known):
        if m["open_time"]:
            u = series_of(m["event_ticker"], known)
            first[u] = min(first.get(u, date.max), day(m["open_time"]))
    rows = []
    for c in cands:
        p = Path("data/scout") / f"{c['id']}.json.gz"
        if not p.exists():
            continue
        with gzip.open(p, "rt", encoding="utf-8") as f:
            ms = json.load(f)
        unit = {m["ticker"]: series_of(m["event_ticker"], known) for m in ms}
        for r in scout_calibration.take(ms):
            if r["status"] == "ok" and unit[r["ticker"]] in first:
                rows.append(quote_row("census", unit[r["ticker"]], r["date"], r["snap"], r["bid"], r["ask"], r["win"],
                                      f"{c['id']}|{r['date']}"))
    return rows, first


def load_earnings():
    markets, ms = earnings_analysis.load()
    raw = [(m["event_ticker"].split("-")[0], day(m["open_time"])) for m in markets if m.get("open_time")]
    built, _ = earnings_analysis.build(markets, ms)
    company = {r["series"]: r["company"] for r in built}
    first: dict[str, date] = {}
    for s, d in raw:  # events dropped by build still count as listings
        u = company.get(s, earnings_analysis.series_suffix(s))
        first[u] = min(first.get(u, date.max), d)
    rows = [quote_row("earnings", r["company"], r["date"], s, r[s]["bid"], r[s]["ask"], r["win"], r["event"])
            for r in built for s in ("D-1", "H-1") if r[s]]
    return rows, first, built


# ------------------------------------------------------------------ age and cells

def add_age(rows, first, family) -> dict:
    """Sets r['age'] (days) and r['censored']."""
    n = defaultdict(int)
    for r in rows:
        f = first[r["unit"]]
        start = day(WINDOW["weather NYC" if r["unit"] == "KXHIGHNY" else family])
        r["age"], r["censored"] = (day(r["date"]) - f).days, (f - start).days <= CENSOR
        n["censored" if r["censored"] else "known"] += 1
    return n


def cell(r, young=YOUNG, cut=CUT) -> str | None:
    if r["age"] < young:
        if r["censored"]:
            return None
        a = "Y"
    else:
        a = "O"
    return a + ("E" if r["date"] < cut else "L")


def is_tradable(r) -> bool:
    return (r["bid"] > 0 and r["ask"] < 1 and 0.1 <= round(r["mid"], 6) < 0.9
            and round(r["ask"] - r["bid"], 6) <= 0.10)


def week(r) -> str:
    y, w, _ = day(r["date"]).isocalendar()
    return f"{r['family']}|{y}-{w:02d}"


# --------------------------------------------------------------------- statistics

def sums(rows, group, key, y):
    """cluster -> {cell: [sum w*y, sum w]}"""
    out = defaultdict(dict)
    for r in rows:
        c = key(r)
        if c is None:
            continue
        s = out[group(r)].setdefault(c, [0.0, 0.0])
        s[0] += r["w"] * r[y]
        s[1] += r["w"]
    return list(out.values())


def cell_means(clusters) -> dict:
    t = defaultdict(lambda: [0.0, 0.0])
    for c in clusters:
        for k, (a, b) in c.items():
            t[k][0] += a
            t[k][1] += b
    return {k: a / b for k, (a, b) in t.items() if b}


def boot(clusters, seed) -> list[dict]:
    rng = random.Random(seed)
    return [cell_means(rng.choices(clusters, k=len(clusters))) for _ in range(BOOT)]


def interval(vals) -> tuple[float, float]:
    v = sorted(x for x in vals if x is not None)
    return v[int(.025 * len(v))], v[int(.975 * len(v)) - 1]


def minus(m, a, b):
    return m[a] - m[b] if a in m and b in m else None


def two_by_two(rows, y="y", young=YOUNG, cut=CUT, seed=SEED) -> dict:
    key = lambda r: cell(r, young, cut)
    n = defaultdict(set)
    for r in rows:
        if key(r):
            n[key(r)].add(r["cluster"])
    ok = {c for c in CELLS if len(n[c]) >= MIN_CLUSTERS}
    use = lambda r: key(r) if key(r) in ok else None
    a, b = sums(rows, lambda r: r["cluster"], use, y), sums(rows, week, use, y)
    out = {"clusters": {c: len(n[c]) for c in CELLS}, "means": cell_means(a) if a else {}, "cell_ci": {},
           "draws": (boot(a, seed) if a else [], boot(b, seed + 1) if b else [])}
    for c in ok:
        out["cell_ci"][c] = interval([m.get(c) for m in out["draws"][0]])
    for name, p, q in (("D", "OE", "YL"), ("fade", "YE", "OL"), ("calendar among old", "OE", "OL"),
                       ("calendar among young", "YE", "YL"), ("age, early", "YE", "OE"), ("age, late", "YL", "OL")):
        if p in ok and q in ok:
            out[name] = (minus(out["means"], p, q), *interval([minus(m, p, q) for m in out["draws"][0]]),
                         *interval([minus(m, p, q) for m in out["draws"][1]]))
    return out


def verdict(d) -> str:
    if d is None:
        return "can't be tested"
    _, lo, hi, wlo, whi = d
    if lo > 0 and wlo > 0:
        return "calendar"
    if hi < 0 and whi < 0:
        return "novelty"
    return "can't tell"


def pooled_d(res: dict[str, dict]):
    fams = [f for f, r in res.items() if "D" in r]
    if not fams:
        return None, []
    point = sum(res[f]["D"][0] for f in fams) / len(fams)
    ivs = []
    for j in (0, 1):
        draws = [[minus(m, "OE", "YL") for m in res[f]["draws"][j]] for f in fams]
        ivs += interval([sum(x) / len(x) if None not in x else None for x in zip(*draws)])
    return (point, *ivs), fams


def ols2(rows, y="y"):
    """y on age and calendar time (per 90 days), clusters resampled. Returns estimates and intervals."""
    rows = [r for r in rows if not r["censored"]]
    t0 = day(CUT)
    by = defaultdict(lambda: [0.0] * 9)
    for r in rows:
        x = (1.0, r["age"] / 90, (day(r["date"]) - t0).days / 90)
        s = by[r["cluster"]]
        for i, v in enumerate((1.0, x[1], x[2], x[1] ** 2, x[1] * x[2], x[2] ** 2, r[y], x[1] * r[y], x[2] * r[y])):
            s[i] += v

    def solve(cs):
        n, a, c, aa, ac, cc, sy, ay, cy = (sum(s[i] for s in cs) for i in range(9))
        saa, sac, scc, say, scy = aa - a * a / n, ac - a * c / n, cc - c * c / n, ay - a * sy / n, cy - c * sy / n
        det = saa * scc - sac * sac
        return (say * scc - scy * sac) / det, (scy * saa - say * sac) / det, sac / (saa * scc) ** .5
    vals = list(by.values())
    rng = random.Random(SEED)
    sims = [solve(rng.choices(vals, k=len(vals))) for _ in range(BOOT)]
    b = solve(vals)
    return {"age per 90 d": (b[0], *interval([s[0] for s in sims])),
            "calendar per 90 d": (b[1], *interval([s[1] for s in sims])),
            "correlation of age and date": b[2], "calls": len(vals)}


def before_after(rows, y):
    out = {}
    for lab, keep in (("before", lambda r: r["date"] < CUT), ("from", lambda r: r["date"] >= CUT)):
        g = [r for r in rows if keep(r)]
        if g:
            cl = sums(g, lambda r: r["cluster"], lambda r: "x", y)
            out[lab] = (cell_means(cl)["x"], *interval([m["x"] for m in boot(cl, SEED)]), len(cl))
    return out


# --------------------------------------------------------------------------- main

def fmt(t):
    return f"{100 * t[0]:+.1f} [{100 * t[1]:+.1f}, {100 * t[2]:+.1f}]" if t else "-"


def show(label, r):
    n = r["clusters"]
    print(f"\n{label}")
    for c, name in (("YE", "young, before July"), ("OE", "old, before July"), ("YL", "young, from July"),
                    ("OL", "old, from July")):
        v = fmt((r["means"][c], *r["cell_ci"][c])) if c in r["cell_ci"] else "too few"
        print(f"  {name:20} clusters {n[c]:4}  {v}")
    for k in ("fade", "D", "calendar among old", "calendar among young", "age, early", "age, late"):
        if k in r:
            print(f"  {k:20} {fmt(r[k])}  by week [{100 * r[k][3]:+.1f}, {100 * r[k][4]:+.1f}]")
    print("  verdict:", verdict(r.get("D")))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--counts", action="store_true", help="cell sizes only, no results")
    args = ap.parse_args(argv)
    fams, firsts = {}, {}
    for f, fn in (("weather", load_weather), ("gas", load_gas), ("tsa", load_tsa), ("census", load_census)):
        fams[f], firsts[f] = fn()
    fams["earnings"], firsts["earnings"], built = load_earnings()
    for f, rows in fams.items():
        add_age(rows, firsts[f], f)
    trad = {f: [{**r, "y": r["mid"] - r["win"], "net": r["bid"] - r["win"] - fee(1 - r["bid"])} for r in rows if is_tradable(r)]
            for f, rows in fams.items()}
    if args.counts:
        for f, rows in trad.items():
            cl, un = defaultdict(set), defaultdict(set)
            for r in rows:
                k = cell(r) or "age unknown"
                cl[k].add(r["cluster"])
                un[k].add(r["unit"])
            print(f, "quotes", len(rows), "| clusters", {k: len(v) for k, v in sorted(cl.items())},
                  "| units", {k: len(v) for k, v in sorted(un.items())})
            fs = sorted(firsts[f].values())
            print("   first listings:", fs[0], "to", fs[-1])
        return 0

    print("=== PRIMARY: midpoint minus settled YES on tradable quotes, cents ===")
    res = {f: two_by_two(rows) for f, rows in trad.items()}
    for f, r in res.items():
        show(f, r)
    d, used = pooled_d(res)
    print(f"\nACROSS FAMILIES (equal weight, {used}): D {fmt(d)}"
          + (f" by week [{100 * d[3]:+.1f}, {100 * d[4]:+.1f}]" if d else "") + f" -> {verdict(d)}")

    print("\n=== (a) other edges ===")
    for f, rows in fams.items():
        lows = [{**r, "y": r["ask"] - r["win"]} for r in rows if r["ask"] < 0.10]
        show(f"{f}: YES ask under 10c, ask minus settled YES", two_by_two(lows))
    rel = {x["event"]: x for x in json.loads((earnings_analysis.DIR / "sec" / "releases.json").read_text())}
    scored, _ = earnings_8k.scored_rows(built, rel, earnings_analysis.DIR)
    b = [{**quote_row("earnings", r["company"], r["date"], "8-K", r["bid"], r["ask"], r["win"], r["event"]),
          "y": r["bid"] - r["win"] - fee(1 - r["bid"])}
         for r in scored if not r["in_release"] and r["after_release"] and r["n_min"] == 1 and .1 <= r["mid"] <= .9]
    company = {r["event"]: r["company"] for r in built}
    agg: dict = {}
    for x in earnings_trades.maker_fills(built, earnings_trades.load_trades(earnings_analysis.DIR), "yes"):
        s = agg.setdefault(x["event"], [x["date"], 0.0, 0.0])
        s[1] += x["n"] * x["pnl"]
        s[2] += x["n"]
    a = [{**quote_row("earnings", company[e], d0, "trades", 0, 0, 0, e), "y": p / n, "w": n}
         for e, (d0, p, n) in agg.items() if n]
    for rows in (a, b):
        add_age(rows, firsts["earnings"], "earnings")
    show("earnings Check B rule: NO on words absent from the release, net P&L", two_by_two(b))
    show("earnings Check A: makers selling YES before calls, per contract", two_by_two(a))

    print("\n=== (b) other thresholds and cut dates: D ===")
    for young, cut in ((90, CUT), (180, CUT), (YOUNG, "2026-06-01"), (YOUNG, "2026-08-01")):
        alt = {f: two_by_two(rows, young=young, cut=cut) for f, rows in trad.items()}
        d, used = pooled_d(alt)
        print(f"  young < {young} d, cut {cut}: " + "; ".join(f"{f} {fmt(r['D'])}" for f, r in alt.items() if "D" in r)
              + f"; across {fmt(d)}")

    print("\n=== (c) earnings: age and calendar together, cents per 90 days ===")
    for k, v in ols2(trad["earnings"]).items():
        print(f"  {k}: {fmt(v) if isinstance(v, tuple) else round(v, 3)}")

    print("\n=== (d) earnings: y by age (days) and quarter, cents (calls) ===")
    q = lambda r: f"{r['date'][:4]}Q{(int(r['date'][5:7]) + 2) // 3}"
    qs = sorted({q(r) for r in trad["earnings"]})
    print("  age      " + "".join(f"{x:>14}" for x in qs))
    for lo, hi in ((0, 60), (60, 120), (120, 240), (240, 9999)):
        line = f"  {lo:>3}-{hi:<5}"
        for x in qs:
            g = [r for r in trad["earnings"] if q(r) == x and lo <= r["age"] < hi]
            k = len({r["cluster"] for r in g})
            line += f"{100 * sum(r['y'] for r in g) / len(g):+8.1f} ({k:3})" if k >= 5 else f"{'-':>14}"
        print(line)

    print("\n=== (e) each known edge, before and from 2026-07-01, net of fees unless noted ===")
    low_no = [{**r, "net": r["bid"] - r["win"] - fee(1 - r["bid"])} for r in fams["weather"]
              if r["ask"] < 0.10 and r["bid"] > 0 and r["unit"] == "KXHIGHNY"]
    gas = [{**r, "net": r["bid"] - r["win"] - fee(1 - r["bid"])} for r in fams["gas"] if r["bid"] > 0]
    known = [("weather NYC: NO on asks under 10c", low_no, "net"),
             ("gas lead 1: daily 22:00, mid 10-30c", [r for r in gas if r["unit"] == "KXAAAGASD" and "22:00" in r["snap"]
                                                     and .1 <= r["mid"] < .3], "net"),
             ("gas lead 2: weekly Thursday", [r for r in gas if r["unit"] == "KXAAAGASW" and "D-4" in r["snap"]
                                             and .1 <= r["mid"] < .9 and round(r["ask"] - r["bid"], 6) <= .05], "net"),
             ("TSA: NO on tradable quotes", trad["tsa"], "net"), ("census: NO on tradable quotes", trad["census"], "net"),
             ("earnings: NO at H-1", [r for r in trad["earnings"] if r["snap"] == "H-1"], "net"),
             ("earnings Check A: makers (no fee)", a, "y"), ("earnings Check B rule", b, "y")]
    for name, rows, y in known:
        o = before_after(rows, y)
        print(f"  {name:38} " + "   ".join(f"{k} {fmt(v)} ({v[3]} clusters)" for k, v in o.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
