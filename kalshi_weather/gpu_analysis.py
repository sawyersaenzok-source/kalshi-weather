"""GPU compute markets (Ornn index): liquidity, calibration, and an index-drift test. No model.

Reads what gpu_history.py saved in data/gpu/. Ground truth is Kalshi's own
settlement (`result`, `expiration_value`); Ornn's API is never called (its terms
forbid automated or scheduled access and building a stored time series).

Fixed before any result below was seen:

1. Liquidity, per series: settled markets, events, settlement dates, lifetime
   volume, median daily volume (sum of hourly candle volume per UTC day, over
   days with a candle), and median spread of two-sided hourly quotes.

2. Calibration: scout_calibration.analyse unchanged (early = halfway through the
   event, late = 3/4, final = 1 h before its scheduled end; date-block bootstrap;
   "tradable" = midpoint 10-90c, bid > 0, spread <= 10c). Groups: weekly (W, WS),
   month-end value (MON), monthly average (MS), "by" (MAX, Q). Only markets that
   settled yes/no count; "scalar" (closed early, no value) are dropped.

3. Index drift, from Kalshi's settled values only:
   * Weekly index series per chip: Friday values from WS (4 PM ET), else W
     (21:00 UTC). Weekly change = log(V_t / V_{t-7d}); only consecutive weeks.
   * Drift: mean weekly change, pooled over chips (week bootstrap).
   * Momentum / mean reversion: slope and correlation of this week's change on
     last week's, pooled over chips; 95% interval resampling weeks.
4. Does the market price that drift? For each WS event and snapshot, the
   market-implied median: two-sided quotes with spread <= 20c, YES midpoints made
   non-increasing in strike (pool adjacent violators), median = strike where the
   curve crosses 0.5 by linear interpolation (skipped if 0.5 isn't bracketed).
   With V_prev = last week's settled value:
     implied move = log(median / V_prev), realised move = log(V_t / V_prev),
     error = realised - implied. If the market ignored a drift the index has,
     error would correlate with last week's change. Reported: mean |implied|
     vs mean |realised| (the "sits near spot, moves ~10%" claim), and the slope
     of error on last week's change with a week bootstrap.
   For the single-strike W markets: win - YES midpoint, split by the sign of last
   week's change.

    python -m kalshi_weather.gpu_analysis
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
from pathlib import Path

from kalshi_weather.history import parse_ts
from kalshi_weather.calibration import price_at
from kalshi_weather.scout_calibration import analyse, snapshot_times

GROUPS = {"weekly": ("W", "WS"), "month-end": ("MON",), "monthly average": ("MS",), "by": ("MAX", "Q")}
BOOT = 2000
SEED = 20261220
MEDIAN_MAX_SPREAD = 0.20


def kind_code(series: str, chip: str) -> str:
    return series[len("KX") + len(chip):]


# ------------------------------------------------------------------ loading

def load(data_dir: Path):
    man = json.loads((data_dir / "manifest.json").read_text())
    markets, candles = [], defaultdict(list)
    for s, info in man.items():
        if not info.get("n_markets"):
            continue
        with Path(info["markets_csv"]).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                r["code"] = kind_code(r["series"], r["chip"]) if r["chip"] else ""
                markets.append(r)
        with Path(info["candles_csv"]).open(encoding="utf-8") as f:
            for c in csv.DictReader(f):
                candles[c["ticker"]].append((int(c["end_period_ts"]), c["yes_bid_close"], c["yes_ask_close"],
                                             c["volume"]))
    for v in candles.values():
        v.sort()
    return markets, candles


def _f(x) -> float | None:
    try:
        return None if x in ("", None) else float(x)
    except ValueError:
        return None


# ---------------------------------------------------------------- liquidity

def liquidity(markets: list[dict], candles: dict) -> list[dict]:
    out = []
    by = defaultdict(list)
    for m in markets:
        by[m["series"]].append(m)
    for s in sorted(by):
        ms = by[s]
        day_vol, spreads = defaultdict(float), []
        for m in ms:
            for t, b, a, v in candles.get(m["ticker"], []):
                day_vol[datetime.fromtimestamp(t, timezone.utc).date()] += _f(v) or 0.0
                b, a = _f(b), _f(a)
                if b is not None and a is not None and b > 0 and a < 1:
                    spreads.append(a - b)
        dates = sorted({m["market_date"] for m in ms if m["market_date"]})
        out.append({
            "series": s, "markets": len(ms), "events": len({m["event_ticker"] for m in ms}),
            "settled_yes_no": sum(m["result"] in ("yes", "no") for m in ms),
            "scalar": sum(m["result"] == "scalar" for m in ms),
            "first_date": dates[0] if dates else "", "last_date": dates[-1] if dates else "",
            "volume": round(sum(_f(m["volume_fp"]) or 0 for m in ms)),
            "median_daily_volume": round(statistics.median(day_vol.values())) if day_vol else "",
            "median_spread": round(statistics.median(spreads), 3) if spreads else "",
            "two_sided_hours": len(spreads),
        })
    return out


# -------------------------------------------------------------- calibration

def scout_format(markets: list[dict], candles: dict) -> list[dict]:
    """Markets in the shape scout_calibration.analyse expects (yes/no results only)."""
    win: dict[str, tuple[float, float]] = {}
    for m in markets:
        o, c = parse_ts(m["open_time"]).timestamp(), parse_ts(m["close_time"]).timestamp()
        a, b = win.get(m["event_ticker"], (o, c))
        win[m["event_ticker"]] = (min(a, o), max(b, c))
    out = []
    for m in markets:
        if m["result"] not in ("yes", "no"):
            continue
        o, e = win[m["event_ticker"]]
        out.append({**m, "event_open": o, "event_end": e,
                    "candles": [list(x) for x in candles.get(m["ticker"], [])]})
    return out


# -------------------------------------------------------------------- index

def weekly_values(markets: list[dict]) -> dict[str, dict[date, float]]:
    """chip -> {Friday: settled value}; WS preferred over W where both exist."""
    vals: dict[str, dict[date, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    for m in markets:
        if m["code"] in ("W", "WS") and m["result"] in ("yes", "no"):
            v = _f(m["expiration_value"])
            if v:
                vals[m["chip"]][date.fromisoformat(m["market_date"])][m["code"]] = v
    return {ch: {d: (x.get("WS") or x["W"]) for d, x in sorted(dd.items())} for ch, dd in vals.items()}


def overlap_check(markets: list[dict]) -> list[tuple]:
    """Fridays where W and WS both settled: (chip, date, W value, WS value)."""
    vals = defaultdict(dict)
    for m in markets:
        if m["code"] in ("W", "WS") and m["result"] in ("yes", "no") and _f(m["expiration_value"]):
            vals[(m["chip"], m["market_date"])][m["code"]] = _f(m["expiration_value"])
    return sorted((k[0], k[1], v["W"], v["WS"]) for k, v in vals.items() if len(v) == 2)


def weekly_changes(wv: dict[str, dict[date, float]]) -> list[dict]:
    rows = []
    for ch, dv in wv.items():
        for d, v in dv.items():
            p = dv.get(d - timedelta(days=7))
            pp = dv.get(d - timedelta(days=14))
            if p:
                rows.append({"chip": ch, "date": d, "value": v, "prev": p, "change": math.log(v / p),
                             "prev_change": math.log(p / pp) if pp else None})
    return rows


def _boot(rows: list, stat, key, boot=BOOT, seed=SEED):
    """Point estimate and 95% interval of stat(rows), resampling groups by key."""
    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    g = list(groups.values())
    rng = random.Random(seed)
    sims = []
    for _ in range(boot):
        s = [r for grp in rng.choices(g, k=len(g)) for r in grp]
        try:
            sims.append(stat(s))
        except (ZeroDivisionError, statistics.StatisticsError):
            pass
    sims.sort()
    return stat(rows), sims[int(.025 * len(sims))], sims[int(.975 * len(sims)) - 1], len(g)


def slope(rows, x="prev_change", y="change"):
    xs, ys = [r[x] for r in rows], [r[y] for r in rows]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    return sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)


def corr(rows, x="prev_change", y="change"):
    return statistics.correlation([r[x] for r in rows], [r[y] for r in rows])


# ---------------------------------------------------------- implied median

def pava_decreasing(ps: list[float]) -> list[float]:
    """Closest non-increasing sequence (pool adjacent violators)."""
    blocks = []  # [sum, count]
    for p in ps:
        blocks.append([p, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] < blocks[-1][0] / blocks[-1][1]:
            s, n = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += n
    out = []
    for s, n in blocks:
        out += [s / n] * n
    return out


def implied_median(quotes: list[tuple[float, float]]) -> float | None:
    """quotes: [(strike, YES mid)]. Strike where the fitted curve crosses 0.5."""
    if len(quotes) < 2:
        return None
    quotes = sorted(quotes)
    ks = [k for k, _ in quotes]
    ps = pava_decreasing([p for _, p in quotes])
    for i in range(len(ks) - 1):
        if ps[i] >= 0.5 >= ps[i + 1] and ps[i] != ps[i + 1]:
            return ks[i] + (ps[i] - 0.5) / (ps[i] - ps[i + 1]) * (ks[i + 1] - ks[i])
    return None


def known_at(dv: dict[date, float], at: float) -> tuple[date, float, float | None] | None:
    """Latest weekly value public at time `at`, counting a Friday's value from 21:00 UTC.

    Returns (Friday, value, log change from the week before or None).
    """
    best = None
    for d in dv:
        if datetime(d.year, d.month, d.day, 21, tzinfo=timezone.utc).timestamp() <= at and (best is None or d > best):
            best = d
    if best is None:
        return None
    p = dv.get(best - timedelta(days=7))
    return best, dv[best], (math.log(dv[best] / p) if p else None)


def ladder_medians(markets: list[dict], candles: dict, wv: dict) -> list[dict]:
    """Implied median per WS event and snapshot, against the value known at the snapshot.

    Correction made after the first run: that run used last week's value even at
    snapshots taken before it was published (WS events open ~6 weeks ahead).
    """
    ev = defaultdict(list)
    for m in markets:
        if m["code"] == "WS" and m["result"] in ("yes", "no") and m["threshold"]:
            ev[m["event_ticker"]].append(m)
    out = []
    for e, ms in sorted(ev.items()):
        ch, d = ms[0]["chip"], date.fromisoformat(ms[0]["market_date"])
        dv = wv.get(ch, {})
        vt = dv.get(d)
        if not vt:
            continue
        o = min(parse_ts(m["open_time"]).timestamp() for m in ms)
        end = max(parse_ts(m["close_time"]).timestamp() for m in ms)
        for snap, at in snapshot_times(o, end).items():
            k = known_at(dv, at)
            if k is None or k[0] >= d:
                continue
            kd, vp, prev_change = k
            when = datetime.fromtimestamp(at, timezone.utc)
            q = []
            for m in ms:
                if not (parse_ts(m["open_time"]).timestamp() < at < parse_ts(m["close_time"]).timestamp()):
                    continue
                cs = candles.get(m["ticker"], [])
                a = price_at([(t, x) for t, b, x, v in cs if x not in ("", None)], when)
                b = price_at([(t, y) for t, y, x, v in cs if y not in ("", None)], when)
                if a and b:
                    ask, bid = float(a[1]), float(b[1])
                    if bid > 0 and ask < 1 and ask - bid <= MEDIAN_MAX_SPREAD:
                        q.append((float(m["threshold"]), (ask + bid) / 2))
            med = implied_median(q)
            if med is None or med <= 0:
                continue
            out.append({"chip": ch, "event": e, "date": d, "snap": snap, "n_quotes": len(q), "median": med,
                        "known_date": kd, "weeks_ahead": (d - kd).days // 7, "prev": vp, "value": vt,
                        "implied": math.log(med / vp), "realised": math.log(vt / vp),
                        "error": math.log(vt / med), "prev_change": prev_change})
    return out


def single_strike(markets: list[dict], candles: dict, wv: dict) -> list[dict]:
    """W markets: YES mid at each snapshot vs result, with last week's change."""
    out = []
    for m in scout_format([m for m in markets if m["code"] == "W"], candles):
        ch, d = m["chip"], date.fromisoformat(m["market_date"])
        cs = m["candles"]
        for snap, at in snapshot_times(m["event_open"], m["event_end"]).items():
            k = known_at(wv.get(ch, {}), at)
            if k is None or k[0] >= d:
                continue
            when = datetime.fromtimestamp(at, timezone.utc)
            a = price_at([(t, x) for t, b, x, v in cs if x not in ("", None)], when)
            b = price_at([(t, y) for t, y, x, v in cs if y not in ("", None)], when)
            if not (a and b) or float(b[1]) <= 0 or float(a[1]) >= 1:
                continue
            out.append({"chip": ch, "date": d, "snap": snap, "mid": (float(a[1]) + float(b[1])) / 2,
                        "spread": float(a[1]) - float(b[1]), "win": int(m["result"] == "yes"),
                        "strike": float(m["threshold"]), "known_date": k[0], "prev": k[1],
                        "prev_change": k[2]})
    return out


# --------------------------------------------------------------------- main

def write(path: Path, rows: list[dict]) -> None:
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def pct(x):
    return f"{100 * x:+.1f}%"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=Path("data/gpu"))
    args = ap.parse_args(argv)
    markets, candles = load(args.dir)

    print("== 1. Liquidity ==")
    liq = liquidity(markets, candles)
    write(args.dir / "gpu_liquidity.csv", liq)
    for r in liq:
        print(f"  {r['series']:13} mk {r['markets']:4} ev {r['events']:3} yes/no {r['settled_yes_no']:4} "
              f"scalar {r['scalar']:3} {r['first_date']}..{r['last_date']} vol {r['volume']:>8} "
              f"med/day {r['median_daily_volume']:>6} spread {r['median_spread']}")

    print("\n== 2. Calibration (scout_calibration.analyse) ==")
    tables, infos = [], []
    for g, codes in GROUPS.items():
        ms = scout_format([m for m in markets if m["code"] in codes], candles)
        if not ms:
            continue
        t, i = analyse(g, ms)
        tables += t
        infos.append(i)
        print(f"\n  {g}: {i['markets']} markets, {i['events']} events")
        for s in ("early", "late", "final", "all"):
            print(f"    {s:6} n {i[s + '_n']:4} two-sided {i[s + '_two_sided']:4} tradable {i[s + '_tradable']:4} "
                  f"spread {i[s + '_spread']} brier {i[s + '_brier']}")
        for r in t:
            if r["snapshot"] == "all" or r["group"] == "tradable":
                print(f"      {r['snapshot']:6}{r['group']:14} vs {r['versus']:3} n {r['n']:4} dates {r['dates']:3} "
                      f"price {100*r['avg_price']:5.1f} won {100*r['settled_yes']:5.1f} gap {100*r['gap']:+5.1f} "
                      f"[{100*r['ci_low']:+.1f}, {100*r['ci_high']:+.1f}]")
    write(args.dir / "gpu_calibration.csv", tables)
    write(args.dir / "gpu_calibration_info.csv", infos)

    print("\n== 3. Index drift (Kalshi settled values) ==")
    ov = overlap_check(markets)
    same = sum(abs(w - s) < 0.006 for _, _, w, s in ov)
    print(f"  W vs WS on the same Friday: {len(ov)} pairs, {same} within half a cent")
    for o in ov:
        if abs(o[2] - o[3]) >= 0.006:
            print(f"    differ: {o}")
    wv = weekly_values(markets)
    for ch, dv in sorted(wv.items()):
        ds = sorted(dv)
        print(f"  {ch:8} {len(ds)} Fridays {ds[0]}..{ds[-1]}  {dv[ds[0]]:.3f} -> {dv[ds[-1]]:.3f}")
    ch_rows = weekly_changes(wv)
    write(args.dir / "gpu_weekly_changes.csv", ch_rows)
    wk = lambda r: r["date"]  # noqa: E731
    m, lo, hi, n = _boot(ch_rows, lambda rs: sum(r["change"] for r in rs) / len(rs), wk)
    absm = statistics.mean(abs(r["change"]) for r in ch_rows)
    print(f"  weekly change, all chips: n {len(ch_rows)} over {n} weeks; mean {pct(m)} [{pct(lo)}, {pct(hi)}]; "
          f"mean |change| {100*absm:.1f}%")
    for ch in sorted(wv):
        rs = [r for r in ch_rows if r["chip"] == ch]
        print(f"    {ch:8} n {len(rs):3} mean {pct(statistics.mean(r['change'] for r in rs))} "
              f"sd {100*statistics.stdev(r['change'] for r in rs):.1f}%")
    pairs = [r for r in ch_rows if r["prev_change"] is not None]
    b, blo, bhi, n = _boot(pairs, slope, wk)
    c, clo, chi, _ = _boot(pairs, corr, wk)
    print(f"  this week's change on last week's: n {len(pairs)} ({n} weeks); slope {b:+.3f} [{blo:+.3f}, {bhi:+.3f}]; "
          f"corr {c:+.3f} [{clo:+.3f}, {chi:+.3f}]")
    for ch in sorted(wv):
        rs = [r for r in pairs if r["chip"] == ch]
        if len(rs) >= 5:
            print(f"    {ch:8} n {len(rs):3} corr {corr(rs):+.3f}")

    print("\n== 4. Does the WS ladder price the drift? ==")
    med = ladder_medians(markets, candles, wv)
    write(args.dir / "gpu_implied_medians.csv", med)
    for snap in ("early", "late", "final"):
        rs = [r for r in med if r["snap"] == snap]
        if not rs:
            continue
        mi = statistics.mean(abs(r["implied"]) for r in rs)
        mr = statistics.mean(abs(r["realised"]) for r in rs)
        me = statistics.mean(abs(r["error"]) for r in rs)
        e, elo, ehi, n = _boot(rs, lambda x: sum(r["error"] for r in x) / len(x), wk)
        hz = statistics.median(r["weeks_ahead"] for r in rs)
        line = (f"  {snap:6} n {len(rs):3} ({n} weeks, median {hz:.0f} wk ahead) mean |implied move| {100*mi:.1f}%  mean |realised move| "
                f"{100*mr:.1f}%  mean |market error| {100*me:.1f}%  mean error {pct(e)} [{pct(elo)}, {pct(ehi)}]")
        pr = [r for r in rs if r["prev_change"] is not None]
        if len(pr) >= 8:
            s, slo, shi, _ = _boot(pr, lambda x: slope(x, "prev_change", "error"), wk)
            si, silo, sihi, _ = _boot(pr, lambda x: slope(x, "prev_change", "implied"), wk)
            line += (f"\n         error on last week's change: slope {s:+.3f} [{slo:+.3f}, {shi:+.3f}] (n {len(pr)});"
                     f" implied move on it: slope {si:+.3f} [{silo:+.3f}, {sihi:+.3f}]")
        print(line)

    print("\n== 4b. Single-strike W markets: win - YES mid, by sign of last week's change ==")
    ss = [r for r in single_strike(markets, candles, wv) if r["prev_change"] is not None]
    write(args.dir / "gpu_w_snapshots.csv", ss)
    for snap in ("early", "late", "final"):
        for sign, f in (("up", lambda x: x > 0), ("down", lambda x: x < 0)):
            rs = [r for r in ss if r["snap"] == snap and f(r["prev_change"])]
            if len(rs) < 3:
                continue
            g, lo, hi, n = _boot(rs, lambda x: sum(r["win"] - r["mid"] for r in x) / len(x), wk)
            print(f"  {snap:6} last week {sign:4} n {len(rs):3} ({n} weeks) mid {100*statistics.mean(r['mid'] for r in rs):5.1f} "
                  f"won {100*statistics.mean(r['win'] for r in rs):5.1f}  gap {100*g:+.1f} [{100*lo:+.1f}, {100*hi:+.1f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
