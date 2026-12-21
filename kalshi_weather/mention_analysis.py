"""Gate 0 for every non-earnings mention market: liquidity, YES overpricing, and did it fade? Kalshi data only.

Input: data/mentions/ from mention_history.py (which also fixes the families and the word sample).
Ground truth is Kalshi's `result`. No transcripts, no orders. The locked earnings modules are imported,
never edited.

Settings fixed 2026-12-21, before any candle had been read (--freeze stored this file's hash first):

  START      Kalshi's Mentions milestone `start_date`. As in section 15, an event is dropped if its
             busiest hour falls outside 1 hour before to 6 hours after that start.
             No milestone (mostly before 2025-09): start = beginning of the busiest hour, used for
             D-1 only and never for H-1, because the peak is known only afterwards. --timing checks this proxy
             on events that do have a milestone (no outcomes used). Results are repeated without them.
  WINDOWS    trump_window contracts pay if a word is said any time before a deadline. Snapshots: 24 h after
             opening (O+1) and 24 h before the deadline in the rules, midnight ET (D-1). Words already
             said are closed by then and drop out, as they would for a trader.
  SNAPSHOTS  all other families: D-1 = start - 24 h and H-1 = start - 1 h. Price = last hourly candle ending
             at or before the snapshot, at most 2 h old. The market must be open at the snapshot.
  TRADABLE   midpoint 10-90c and spread 10c or less. Sides, fee and gaps exactly as in section 15.
  INTERVALS  95%, 2,000 resamples of whole events.

  Q2 PRIMARY per family: net P&L per contract of buying NO at 1 - bid on every tradable quote at H-1 (O+1 for
             trump_window). "Edge" means the interval excludes zero; with 9 families, one false positive in
             20 per side is expected, so 99.5% intervals are printed too.
     SECONDARY D-1; 10c midpoint buckets; YES side; ask buckets on all two-sided quotes; before and from
             2026-07-01 (section 18's cut); first and second half of each family's own events.

  Q3 EDGE y = midpoint - settled YES on tradable quotes, all snapshots pooled (as section 18).
     (a) FADE per family: F = mean y before 2026-07-01 minus from then on. "Faded" if F > 0 with both the event
         and the ISO-week interval excluding zero. Each side needs 20 events, else "can't be tested".
         "Nothing to fade" if the y interval before the cut includes zero.
     (b) AGE OR CALENDAR, across families. Launch = first event of the family's main run of listings (runs are
         split by gaps over 90 days, since earnings come in quarterly seasons; the run with most events counts), same rule for earnings. Earnings faded about
         2026-07-01, at age A* = 2026-07-01 minus its launch. "Late" families launched 90+ days after earnings,
         so they were younger than A* for at least three months after the cut. Only quotes at family age below
         A* are used. Calendar predicts F > 0 for them; own age predicts F = 0.
         Decider: mean F of the late families, equal weight. "calendar" if above zero on both intervals;
         "own age" if the event interval's top is below half the earnings F; otherwise "can't tell".
         "Early" families (launched up to 90 days either side of earnings, or before) are reported but
         can't separate the two.
     (c) SECTION 18's TEST within each family: units = series, young = under 120 days since first listing, D = old
         before July minus young after. Same verdict rules, and pooled across families.
     (d) y by family and calendar quarter, and by family age. Descriptive.
     The 2026-08-01 and 2026-06-01 cuts are repeated for (a) and (b).

    python -m kalshi_weather.mention_analysis --freeze     # once, before any result
    python -m kalshi_weather.mention_analysis --timing     # start-time proxy check, no outcomes
    python -m kalshi_weather.mention_analysis              # results
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from kalshi_weather.earnings_analysis import (HOUR, ci, fee, milestone_map, quote_at, side_stats, tradable,
                                              two_sided, word_of, write)
from kalshi_weather.edge_age import CUT, add_age, boot, cell_means, interval, sums, two_by_two, verdict, week
from kalshi_weather.history import parse_ts
from kalshi_weather.mention_history import ALL_FAMILIES, OUT, family, load_gz, sample

DAY = 86400
MIN_EVENTS, LATE_BY = 20, 90
DEADLINE_RE = re.compile(r"before ([A-Z][a-z]{2})[a-z]* (\d{1,2}), (\d{4})")
ET = ZoneInfo("America/New_York")
HASHED = ("mention_analysis.py", "mention_history.py")


# ------------------------------------------------------------------ rows

def deadline(rules: str) -> float | None:
    """Midnight ET at the start of the last 'before <date>' in the rules."""
    hits = DEADLINE_RE.findall(" ".join((rules or "").split()))
    if not hits:
        return None
    mon, d, y = hits[-1]
    return datetime.strptime(f"{mon} {d} {y}", "%b %d %Y").replace(tzinfo=ET).timestamp()


def peak_hour(rs: list[dict]) -> int | None:
    """End of the event's busiest hour."""
    vol = Counter()
    for m in rs:
        for c in m["candles"]:
            vol[c[0]] += float(c[4] or 0)
    return max(vol, key=vol.get) if vol and max(vol.values()) > 0 else None


def snapshots(fam: str, m: dict, start: float | None, has_ms: bool, op: float) -> dict[str, float]:
    if fam == "trump_window":
        d = deadline(m.get("rules_primary"))
        return {} if d is None else {"O+1": op + DAY, "D-1": d - DAY}
    return {"D-1": start - DAY, "H-1": start - HOUR} if has_ms else {"D-1": start - DAY}


def load(d: Path = OUT) -> tuple[list[dict], dict, dict]:
    """Sampled markets with candles attached, milestones, and first listing per series (all markets)."""
    ms = milestone_map(json.loads((d / "milestones.json").read_text(encoding="utf-8")))
    out, first = [], {}
    for s in json.loads((d / "series.json").read_text(encoding="utf-8")):
        t, meta = s["ticker"], load_gz(d / "meta" / f"{s['ticker']}.json.gz")
        if meta:
            first[t] = min(date.fromisoformat(m["open_time"][:10]) for m in meta)
        cands = load_gz(d / "candles" / f"{t}.json.gz")
        for m in sample(t, (s.get("contract_terms_url") or "").split("/")[-1], meta, ms):
            out.append({**m, "series": t, "candles": sorted(cands.get(m["ticker"], []), key=lambda c: c[0])})
    return out, ms, first


def build(markets: list[dict], ms: dict[str, dict]) -> tuple[list[dict], dict]:
    """One row per market and snapshot with a quote."""
    info, by = Counter(), defaultdict(list)
    for m in markets:
        by[m["event_ticker"]].append(m)
    rows = []
    for e, rs in by.items():
        fam = family(rs[0]["series"])
        info[f"{fam}: events"] += 1
        mil, peak, start = ms.get(e), peak_hour(rs), None
        if fam != "trump_window":
            if mil:
                start = parse_ts(mil["start_date"]).timestamp()
                if peak is not None and not start - HOUR <= peak <= start + 6 * HOUR:
                    info[f"{fam}: dropped, busiest hour outside the event"] += 1
                    continue
            elif peak is None:
                info[f"{fam}: dropped, no start time and no volume"] += 1
                continue
            else:
                start = peak - HOUR
                info[f"{fam}: start estimated"] += 1
        for m in rs:
            op, cl = parse_ts(m["open_time"]).timestamp(), parse_ts(m["close_time"]).timestamp()
            for snap, t in snapshots(fam, m, start, bool(mil), op).items():
                if not op < t < cl:
                    continue
                info[f"{fam}: {snap} open"] += 1
                q = quote_at(m["candles"], t)
                if q is None:
                    continue
                d = datetime.fromtimestamp(t if fam == "trump_window" else start, timezone.utc).date().isoformat()
                rows.append({"family": fam, "unit": m["series"], "series": m["series"], "event": e, "cluster": e,
                             "ticker": m["ticker"], "word": word_of(m), "date": d, "snap": snap, "bid": q[0], "ask": q[1],
                             "mid": (q[0] + q[1]) / 2, "win": int(m["result"] == "yes"), "w": 1.0,
                             "est": not mil and fam != "trump_window", "q": {"bid": q[0], "ask": q[1]}})
    for r in rows:
        r["ok"], r["two"] = tradable(r["q"]), two_sided(r["q"])
        r["y"] = r["mid"] - r["win"]
        r["net"] = r["bid"] - r["win"] - fee(1 - r["bid"])
    return rows, dict(info)


# ----------------------------------------------------------------- statistics

def main_snap(fam: str) -> str:
    return "O+1" if fam == "trump_window" else "H-1"


def stats(rs: list[dict]) -> dict:
    s = side_stats(rs, "q")
    return {"n": len(rs), "events": s["no_net"]["events"], "ask": s["avg_ask"], "bid": s["avg_bid"], "yes": s["won"],
            **{f"{k}{x}": s[k][f] for k in ("yes_gap", "no_gap", "no_net", "yes_net")
               for x, f in (("", "mean"), ("_lo", "lo"), ("_hi", "hi"))}}


def wide(rs: list[dict]) -> tuple[float, float]:
    """99.5% event-resampled interval of the NO net P&L."""
    v = sorted(m["x"] for m in boot(sums(rs, lambda r: r["cluster"], lambda r: "x", "net"), 5))
    return v[int(.0025 * len(v))], v[int(.9975 * len(v)) - 1]


def fade(rs: list[dict], cut: str = CUT) -> dict | None:
    """F = mean y before minus from the cut, with event and week intervals and the draws."""
    side = lambda r: "B" if r["date"] < cut else "A"
    n = {k: len({r["cluster"] for r in rs if side(r) == k}) for k in "BA"}
    if min(n.values()) < MIN_EVENTS:
        return {"n": n}
    ev, wk = sums(rs, lambda r: r["cluster"], side, "y"), sums(rs, week, side, "y")
    de, dw = boot(ev, 1), boot(wk, 2)
    diff = lambda m: m["B"] - m["A"] if "A" in m and "B" in m else None
    m = cell_means(ev)
    out = {"n": n, "B": (m["B"], *interval([x.get("B") for x in de])), "A": (m["A"], *interval([x.get("A") for x in de])),
           "draws": ([diff(x) for x in de], [diff(x) for x in dw])}
    out["F"] = (diff(m), *interval(out["draws"][0]), *interval(out["draws"][1]))
    return out


def fade_verdict(f: dict) -> str:
    if "F" not in f:
        return "can't be tested"
    if f["B"][1] <= 0:
        return "nothing to fade"
    return "faded" if f["F"][1] > 0 and f["F"][3] > 0 else "can't tell"


def launch(event_dates: list[date]) -> date:
    """First event of the main run of listings (runs split by gaps over 90 days)."""
    runs: list[list[date]] = []
    for d in sorted(event_dates):
        if runs and (d - runs[-1][-1]).days <= 90:
            runs[-1].append(d)
        else:
            runs.append([d])
    return max(runs, key=len)[0]


def pooled(fs: list[dict]):
    pt = sum(f["F"][0] for f in fs) / len(fs)
    iv = []
    for j in (0, 1):
        iv += interval([sum(x) / len(x) if None not in x else None for x in zip(*(f["draws"][j] for f in fs))])
    return (pt, *iv)


def c(t) -> str:
    return "-" if t is None else f"{100 * t[0]:+.1f} [{100 * t[1]:+.1f}, {100 * t[2]:+.1f}]"


def cw(t) -> str:
    return c(t) + f" wk [{100 * t[3]:+.1f}, {100 * t[4]:+.1f}]"


def line(label: str, rs: list[dict]) -> None:
    if len({r["event"] for r in rs}) < 5:
        print(f"  {label:34} n {len(rs)} (too few)")
        return
    s = stats(rs)
    print(f"  {label:34} n {s['n']:5} ev {s['events']:4} ask {100*s['ask']:5.1f} bid {100*s['bid']:5.1f} YES {100*s['yes']:5.1f} | "
          f"YES gap {c((s['yes_gap'], s['yes_gap_lo'], s['yes_gap_hi']))} | NO gap {100*s['no_gap']:+.1f} "
          f"net {c((s['no_net'], s['no_net_lo'], s['no_net_hi']))}")


# ------------------------------------------------------------------ reports

def census(d: Path = OUT) -> list[dict]:
    """Q1: every series, all settled markets (metadata only)."""
    opened = Counter(m["event_ticker"].split("-")[0] for m in json.loads((d / "open.json").read_text(encoding="utf-8")))
    out = []
    for s in json.loads((d / "series.json").read_text(encoding="utf-8")):
        ms = load_gz(d / "meta" / f"{s['ticker']}.json.gz")
        last = max((m["settlement_ts"][:10] for m in ms), default="")
        out.append({"family": family(s["ticker"]), "series": s["ticker"], "title": s["title"], "markets": len(ms),
                    "events": len({m["event_ticker"] for m in ms}), "first_open": min((m["open_time"][:10] for m in ms), default=""),
                    "last_settled": last, "volume": round(sum(float(m.get("volume_fp") or 0) for m in ms)),
                    "median_volume": round(median(float(m.get("volume_fp") or 0) for m in ms)) if ms else "",
                    "open_now": opened[s["ticker"]],
                    "settled_last_30d": sum(m["settlement_ts"][:10] >= "2026-11-21" for m in ms)})
    return sorted(out, key=lambda r: (r["family"], -r["volume"]))


def timing(markets, ms) -> None:
    by = defaultdict(list)
    for m in markets:
        if m["event_ticker"] in ms and family(m["series"]) != "trump_window":
            by[m["event_ticker"]].append(m)
    err = [(peak_hour(v) - HOUR - parse_ts(ms[e]["start_date"]).timestamp()) / HOUR for e, v in by.items() if peak_hour(v)]
    err.sort()
    print(f"estimated minus scheduled start, hours, {len(err)} events:",
          {p: round(err[int(p / 100 * len(err))], 1) for p in (5, 10, 25, 50, 75, 90, 95)},
          "within 3 h:", round(sum(abs(x) <= 3 for x in err) / len(err), 3))


def digest() -> dict:
    return {f: hashlib.sha256((Path(__file__).parent / f).read_bytes()).hexdigest() for f in HASHED}


def earnings_rows():
    from kalshi_weather.edge_age import is_tradable, load_earnings
    rows, _, built = load_earnings()
    dates = {r["event"]: date.fromisoformat(r["date"]) for r in built}
    return [{**r, "y": r["mid"] - r["win"]} for r in rows if is_tradable(r)], launch(list(dates.values()))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--freeze", action="store_true")
    ap.add_argument("--timing", action="store_true")
    args = ap.parse_args(argv)
    frozen = OUT / "settings_frozen.json"
    if args.freeze:
        if frozen.exists():
            print("already frozen:", frozen.read_text())
            return 1
        frozen.write_text(json.dumps({"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sha256": digest()}, indent=1))
        print(frozen.read_text())
        return 0
    if not frozen.exists() or json.loads(frozen.read_text())["sha256"] != digest():
        print("NOTE: this file or mention_history.py differs from the frozen settings")

    markets, ms, first = load()
    if args.timing:
        timing(markets, ms)
        return 0

    cen = census()
    write(OUT / "series_census.csv", cen)
    rows, info = build(markets, ms)
    fams = [f for f in ALL_FAMILIES if any(r["family"] == f for r in rows)]
    print("=== Q1 families (all settled markets; quotes from the sample) ===")
    for f in ALL_FAMILIES:
        g = [x for x in cen if x["family"] == f and x["markets"]]
        print(f"{f:15} series {len(g):3} events {sum(x['events'] for x in g):5} markets {sum(x['markets'] for x in g):6} "
              f"{min(x['first_open'] for x in g)}..{max(x['last_settled'] for x in g)} vol {sum(x['volume'] for x in g)/1e6:6.1f}M "
              f"settled last 30d {sum(x['settled_last_30d'] for x in g)} open {sum(x['open_now'] for x in g)}")
        for s in ("O+1", "D-1", "H-1"):
            q = [r for r in rows if r["family"] == f and r["snap"] == s]
            two = [r for r in q if r["two"]]
            if two:
                print(f"    {s}: open {info[f'{f}: {s} open']} quoted {len(q)} two-sided {len(two)} tradable {sum(r['ok'] for r in q)} "
                      f"events {len({r['event'] for r in q if r['ok']})} median spread {100*median(r['ask']-r['bid'] for r in two):.0f}c")
        print("    ", {k.split(': ')[1]: v for k, v in info.items() if k.startswith(f + ":") and "open" not in k})

    good = [r for r in rows if r["ok"]]
    table = []

    def rec(f, group, rs):
        if len({r["event"] for r in rs}) >= 5:
            table.append({"family": f, "group": group, **stats(rs)})
        line(group, rs)

    print("\n=== Q2 calibration, tradable quotes, cents ===")
    prim = [r for r in good if r["snap"] == main_snap(r["family"])]
    for f in ["ALL", *fams]:
        g = [r for r in prim if f in ("ALL", r["family"])]
        print(f)
        rec(f, "PRIMARY " + ("H-1 / O+1" if f == "ALL" else main_snap(f)), g)
        if len({r["event"] for r in g}) >= 5:
            lo, hi = wide(g)
            print(f"      99.5% interval of NO net [{100*lo:+.1f}, {100*hi:+.1f}]")
        rec(f, "D-1", [r for r in good if r["snap"] == "D-1" and f in ("ALL", r["family"])])
        rec(f, "D-1 without estimated starts", [r for r in good if r["snap"] == "D-1" and not r["est"] and f in ("ALL", r["family"])])
        rec(f, "main, before 2026-07-01", [r for r in g if r["date"] < CUT])
        rec(f, "main, from 2026-07-01", [r for r in g if r["date"] >= CUT])
        dates = sorted({r["event"]: r["date"] for r in g}.values())
        if dates:
            half = dates[len(dates) // 2]
            rec(f, f"main, own first half (< {half})", [r for r in g if r["date"] < half])
            rec(f, f"main, own second half (>= {half})", [r for r in g if r["date"] >= half])
        for b in range(1, 9):
            rec(f, f"main, mid {10*b}-{10*b+10}c", [r for r in g if min(int(round(r["mid"] * 10, 6)), 9) == b])
        for b in range(10):
            rec(f, f"main, two-sided, ask {10*b}-{10*b+10}c",
                [r for r in rows if r["two"] and r["snap"] == main_snap(r["family"]) and f in ("ALL", r["family"])
                 and min(int(round(r["ask"] * 10, 6)), 9) == b])
    write(OUT / "calibration.csv", table)

    print("\n=== Q3 (a) midpoint minus settled YES, before and from 2026-07-01, cents ===")
    earn, e_launch = earnings_rows()
    by_f = {"earnings": earn, **{f: [r for r in good if r["family"] == f] for f in fams}}
    start = {"earnings": e_launch}
    for f in fams:
        start[f] = launch([date.fromisoformat(d) for d in {r["event"]: r["date"] for r in rows if r["family"] == f}.values()])
    a_star = (date.fromisoformat(CUT) - e_launch).days
    late = [f for f in fams if (start[f] - e_launch).days >= LATE_BY]
    print(f"earnings launch {e_launch}, A* = {a_star} days; late families: {late}")
    for cut in (CUT, "2026-06-01", "2026-08-01"):
        print(f"-- cut {cut}")
        res = {f: fade(rs, cut) for f, rs in by_f.items()}
        for f, x in res.items():
            print(f"  {f:15} launch {start[f]} age at cut {(date.fromisoformat(cut) - start[f]).days:4} d, events {x['n']['B']}/{x['n']['A']} "
                  + (f"before {c(x['B'])} from {c(x['A'])} F {cw(x['F'])}" if "F" in x else "") + f" -> {fade_verdict(x)}")
        # (b): late families, quotes at family age below A* (at the main cut the age limit binds only late in the data)
        young = {f: fade([r for r in by_f[f] if (date.fromisoformat(r["date"]) - start[f]).days < a_star], cut) for f in late}
        use = [f for f in late if "F" in young[f]]
        if use:
            p, ef = pooled([young[f] for f in use]), res["earnings"]["F"][0]
            v = "calendar" if p[1] > 0 and p[3] > 0 else "own age" if p[2] < ef / 2 else "can't tell"
            print(f"  (b) late families {use}: F {cw(p)}; earnings F {100*ef:+.1f} -> {v}")
        early = [f for f in fams if f not in late and "F" in res[f]]
        if early:
            print(f"      early families {early}: F {cw(pooled([res[f] for f in early]))}")

    print("\n=== Q3 (c) section 18's test inside each family (units = series, young < 120 days) ===")
    from kalshi_weather import edge_age
    ds = []
    for f in fams:
        edge_age.WINDOW[f] = "2021-01-01"
        add_age(by_f[f], first, f)
        t = two_by_two(by_f[f])
        print(f"  {f:15} events {t['clusters']} " + " ".join(f"{k} {c((t['means'][k], *t['cell_ci'][k]))}" for k in edge_age.CELLS if k in t["cell_ci"])
              + (f" | D {cw(t['D'])}" if "D" in t else "") + f" -> {verdict(t.get('D'))}")
        ds.append((f, t))
    d, used = edge_age.pooled_d(dict(ds))
    if d:
        print(f"  across {used}: D {cw(d)} -> {verdict(d)}")

    print("\n=== Q3 (d) y by quarter, and by family age in 120-day steps: cents (events) ===")
    qtr = lambda r: f"{r['date'][:4]}Q{(int(r['date'][5:7]) + 2) // 3}"
    for name, key in (("quarter", qtr), ("age", lambda r: max(0, (date.fromisoformat(r["date"]) - start[r["family"]]).days) // 120 * 120)):
        cols = sorted({key(r) for rs in by_f.values() for r in rs})
        print(f"  {name:15}" + "".join(f"{str(x):>14}" for x in cols))
        for f, rs in by_f.items():
            s = f"  {f:15}"
            for x in cols:
                g = [r for r in rs if key(r) == x]
                k = len({r["cluster"] for r in g})
                s += f"{100 * sum(r['y'] for r in g) / len(g):+8.1f} ({k:3})" if k >= 5 else f"{'-':>14}"
            print(s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
