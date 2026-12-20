"""Gate 0 for earnings-call mention markets: liquidity, calibration, repeat words, rules. Kalshi data only.

Input: data/earnings/ from earnings_history.py. No transcripts, no model beyond
the walk-forward repeat-word check below. Ground truth is Kalshi's `result`.

Settings fixed 2026-12-20, before any result was computed:

  Universe   settled markets with result yes/no in every earnings-mention series.
             "Event does not qualify/occur" strikes are dropped.
  Call start Kalshi's company_report milestone `start_date` for the event (scheduled
             start). Events with no milestone are dropped. Timing check: if any market
             in the event shows yes_bid >= 0.95 in a candle ending more than 1 hour
             before the start (a word "hit" before the call), the event is flagged
             and dropped.
  Snapshots  D-1 = start - 24 h, H-1 = start - 1 h. Price = last hourly candle
             ending at or before the snapshot, at most 2 h old; the market must have
             opened before the snapshot. An ask of $1.00 or a bid of $0 is no quote.
  Tradable   two-sided, midpoint 10-90c, spread of 10c or less (as scout_calibration).
  Sides      YES buyer pays the ask: gap = settled YES - ask.
             NO buyer pays 1 - bid:  gap = settled NO - (1 - bid) = bid - settled YES.
             Net P&L per contract also deducts Kalshi's taker fee
             0.07 * P * (1 - P), rounded up to $0.0001.
  Word key   company + word: custom_strike.Word (else yes_sub_title), lowercased,
             spaces collapsed, spaces around "/" removed, a trailing "(N+ times)"
             split off as a count threshold N (default 1). Company = the milestone's
             company ticker when the series has one, else the series suffix.
  Word type  first    the company's first event in the data (no history)
             repeat   the same word key was offered for the company in an earlier event
             new      not offered before, company has an earlier event
  Intervals  95%, 2,000 resamples of whole events (one call = one cluster).
  Repeat-word test
             Pairs: a word key offered in an event and in the company's immediately
             previous event. last_hit = that previous result. Quotes: two-sided with a
             spread of 10c or less. Predictors, scored on the same pairs:
               market     the midpoint
               history    walk-forward: hit rate among pairs from earlier call dates with
                          the same last_hit (needs 100 earlier pairs)
               blend      walk-forward logistic regression of hit on logit(mid) and
                          last_hit, fitted on earlier call dates (needs 200 earlier pairs)
             "Last quarter predicts better than the price" means history or blend has a
             lower Brier score than market, with the event-bootstrap interval of the
             difference below zero.

    python -m kalshi_weather.earnings_analysis
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from statistics import median

from kalshi_weather.calibration import bucket_label
from kalshi_weather.history import parse_ts
from kalshi_weather.scout_calibration import boot_ci

DIR = Path("data/earnings")
HOUR = 3600
SNAPS = {"D-1": 24 * HOUR, "H-1": HOUR}
STALE = 2 * HOUR
TIGHT = 0.10
PREFIX_RE = re.compile(r"^KX(?:EARNINGSMENTION|EARNIGNSMENTION|MENTIONEARN)")
COUNT_RE = re.compile(r"\s*\((\d+)\+?\s*times?\)\s*$", re.I)
NOQUAL_RE = re.compile(r"does not (?:qualify|occur)|not qualify", re.I)


# ------------------------------------------------------------------ parsing

def series_suffix(series: str) -> str:
    if series in ("KXBRKEM", "KXBRKMENTION"):
        return "BRK"
    return PREFIX_RE.sub("", series)


def word_of(m: dict) -> str:
    return ((m.get("custom_strike") or {}).get("Word") or m.get("yes_sub_title") or "").strip()


def word_key(word: str) -> tuple[str, int]:
    """'Muse (3+ times)' -> ('muse', 3); 'VR / Virtual Reality' -> ('vr/virtual reality', 1)."""
    n = 1
    mm = COUNT_RE.search(word)
    if mm:
        n, word = int(mm.group(1)), word[:mm.start()]
    w = " ".join(word.lower().replace("\u2019", "'").strip(" \"'").split())
    return re.sub(r"\s*/\s*", "/", w), n


def fee(p: float) -> float:
    """Kalshi taker fee per contract at price p, rounded up to $0.0001."""
    f = Decimal("0.07") * Decimal(str(p)) * (1 - Decimal(str(p)))
    return float(f.quantize(Decimal("0.0001"), rounding=ROUND_CEILING))


def milestone_map(milestones: list[dict]) -> dict[str, dict]:
    """event_ticker -> milestone (latest updated if several)."""
    out: dict[str, dict] = {}
    for m in milestones:
        evs = set(m.get("primary_event_tickers") or [])
        main = (m.get("details") or {}).get("main_game_event_ticker")
        if main:
            evs.add(main)
        for e in evs:
            if e not in out or m.get("last_updated_ts", "") > out[e].get("last_updated_ts", ""):
                out[e] = m
    return out


def quote_at(candles: list[list], t: float) -> tuple[float, float] | None:
    """(bid, ask) from the last candle ending at or before t, at most STALE old."""
    best = None
    for c in candles:
        if c[0] <= t:
            best = c
        else:
            break
    if best is None or t - best[0] > STALE or best[1] in (None, "") or best[2] in (None, ""):
        return None
    return float(best[1]), float(best[2])


# --------------------------------------------------------------- build rows

def load(d: Path = DIR) -> tuple[list[dict], dict[str, dict]]:
    markets = []
    for p in sorted((d / "markets").glob("*.json.gz")):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            markets += json.load(f)
    return markets, milestone_map(json.loads((d / "milestones.json").read_text()))


def build(markets: list[dict], ms: dict[str, dict]) -> tuple[list[dict], dict]:
    """One row per usable market with call start, word key, type and snapshot quotes."""
    info = Counter()
    by_event: dict[str, list[dict]] = defaultdict(list)
    for m in markets:
        info["markets"] += 1
        if m.get("result") not in ("yes", "no"):
            info["dropped: result " + str(m.get("result"))] += 1
            continue
        if NOQUAL_RE.search(word_of(m)):
            info["dropped: does-not-qualify strike"] += 1
            continue
        for c in m["candles"]:
            c[0] = int(c[0])
        m["candles"].sort(key=lambda c: c[0])
        by_event[m["event_ticker"]].append(m)

    # company per series: majority milestone ticker
    tick = defaultdict(Counter)
    for e, rs in by_event.items():
        t = ((ms.get(e) or {}).get("details") or {}).get("ticker")
        if t:
            tick[rs[0]["event_ticker"].split("-")[0]][t.upper()] += 1

    rows = []
    for e, rs in by_event.items():
        mil = ms.get(e)
        if not mil:
            info["events dropped: no milestone"] += 1
            info["markets dropped: no milestone"] += len(rs)
            continue
        start = parse_ts(mil["start_date"]).timestamp()
        vol = Counter()
        for m in rs:
            for c in m["candles"]:
                vol[c[0]] += float(c[4] or 0)
        peak = max(vol, key=vol.get) if vol and max(vol.values()) > 0 else None
        if peak is not None and not (start - HOUR <= peak <= start + 6 * HOUR):
            info["events dropped: volume peak outside call window"] += 1
            info["markets dropped: volume peak outside call window"] += len(rs)
            continue
        series = e.split("-")[0]
        company = tick[series].most_common(1)[0][0] if tick[series] else series_suffix(series)
        for m in rs:
            w = word_of(m)
            base, n = word_key(w)
            r = {"ticker": m["ticker"], "event": e, "series": series, "company": company,
                 "start": start, "date": datetime.fromtimestamp(start, timezone.utc).date().isoformat(),
                 "word": w, "base": base, "n_min": n, "win": int(m["result"] == "yes"),
                 "volume": float(m.get("volume_fp") or 0),
                 "vol_pre": sum(float(c[4] or 0) for c in m["candles"] if c[0] <= start),
                 "multiword": " " in base, "alternatives": "/" in base,
                 "rules2": m.get("rules_secondary") or "", "open": parse_ts(m["open_time"]).timestamp()}
            for s, lead in SNAPS.items():
                t = start - lead
                q = quote_at(m["candles"], t) if r["open"] < t else None
                r[s] = None if q is None else {"bid": q[0], "ask": q[1]}
            rows.append(r)
    info["events used"] = len({r["event"] for r in rows})
    info["markets used"] = len(rows)
    classify(rows)
    return rows, dict(info)


def classify(rows: list[dict]) -> None:
    """Word type, and the previous-event result for consecutive offers."""
    by_co = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_co[r["company"]][(r["start"], r["event"])].append(r)
    for co, evs in by_co.items():
        order = sorted(evs)
        seen: set = set()
        prev: dict = {}
        for i, k in enumerate(order):
            cur = {}
            for r in evs[k]:
                key = (r["base"], r["n_min"])
                r["type"] = "first" if i == 0 else ("repeat" if key in seen else "new")
                r["last_hit"] = prev.get(key)
                cur[key] = r["win"]
            seen |= set(cur)
            prev = cur


# ------------------------------------------------------------- statistics

def two_sided(q) -> bool:
    return q is not None and q["bid"] > 0 and q["ask"] < 1


def tradable(q) -> bool:
    return (two_sided(q) and 0.1 <= round((q["bid"] + q["ask"]) / 2, 6) < 0.9
            and round(q["ask"] - q["bid"], 6) <= TIGHT)


def ci(pairs: list[tuple[str, float]]) -> dict:
    if not pairs:
        return {"n": 0}
    m, lo, hi, k = boot_ci(pairs)
    return {"n": len(pairs), "events": k, "mean": m, "lo": lo, "hi": hi}


def side_stats(rs: list[dict], snap: str) -> dict:
    """YES at ask and NO at 1 - bid: gap and net-of-fee P&L per contract."""
    yes = [(r["event"], r["win"] - r[snap]["ask"]) for r in rs]
    yes_net = [(r["event"], r["win"] - r[snap]["ask"] - fee(r[snap]["ask"])) for r in rs]
    no = [(r["event"], r[snap]["bid"] - r["win"]) for r in rs]
    no_net = [(r["event"], r[snap]["bid"] - r["win"] - fee(1 - r[snap]["bid"])) for r in rs]
    return {"yes_gap": ci(yes), "yes_net": ci(yes_net), "no_gap": ci(no), "no_net": ci(no_net),
            "avg_ask": sum(r[snap]["ask"] for r in rs) / len(rs) if rs else None,
            "avg_bid": sum(r[snap]["bid"] for r in rs) / len(rs) if rs else None,
            "won": sum(r["win"] for r in rs) / len(rs) if rs else None}


def liquidity(rows: list[dict]) -> list[dict]:
    out = []
    ev = defaultdict(list)
    for r in rows:
        ev[r["event"]].append(r)
    for s in SNAPS:
        quoted = [r for r in rows if r[s] is not None]
        two = [r for r in quoted if two_sided(r[s])]
        out.append({"snapshot": s, "markets": len(rows), "with_candle": len(quoted), "two_sided": len(two),
                    "tradable": sum(tradable(r[s]) for r in rows),
                    "events_with_tradable": len({r["event"] for r in rows if tradable(r[s])}),
                    "median_spread": median(r[s]["ask"] - r[s]["bid"] for r in two) if two else None})
    out.append({"snapshot": "volume", "markets": len(rows), "events": len(ev),
                "median_market_volume": median(r["volume"] for r in rows),
                "median_event_volume": median(sum(x["volume"] for x in v) for v in ev.values()),
                "share_traded_before_start": sum(r["vol_pre"] for r in rows) / max(1, sum(r["volume"] for r in rows)),
                "median_words_per_event": median(len(v) for v in ev.values())})
    return out


def calibration(rows: list[dict]) -> list[dict]:
    out = []

    def add(snap, group, rs):
        if rs:
            st = side_stats(rs, snap)
            out.append({"snapshot": snap, "group": group, **flat(st)})

    for s in SNAPS:
        t = [r for r in rows if tradable(r[s])]
        add(s, "tradable: all", t)
        for ty in ("first", "repeat", "new"):
            add(s, f"tradable: {ty}", [r for r in t if r["type"] == ty])
        mid_date = sorted(r["date"] for r in t)[len(t) // 2] if t else ""
        add(s, f"tradable: before {mid_date} (post hoc)", [r for r in t if r["date"] < mid_date])
        add(s, f"tradable: from {mid_date} (post hoc)", [r for r in t if r["date"] >= mid_date])
        add(s, "tradable: count threshold (N>=2)", [r for r in t if r["n_min"] >= 2])
        add(s, "tradable: single mention", [r for r in t if r["n_min"] == 1])
        for b in range(1, 9):
            add(s, f"tradable: mid {bucket_label(b)}",
                [r for r in t if b == min(int((r[s]["bid"] + r[s]["ask"]) / 2 * 10), 9)])
        two = [r for r in rows if two_sided(r[s])]
        for b in range(10):
            add(s, f"two-sided: ask {bucket_label(b)}", [r for r in two if min(int(r[s]["ask"] * 10), 9) == b])
    return out


def flat(st: dict) -> dict:
    o = {"avg_ask": st["avg_ask"], "avg_bid": st["avg_bid"], "settled_yes": st["won"]}
    for k in ("yes_gap", "yes_net", "no_gap", "no_net"):
        for f, v in st[k].items():
            o[f"{k}_{f}"] = v
    return o


# ------------------------------------------------------- repeat-word test

def _logit(p: float) -> float:
    p = min(max(p, 0.01), 0.99)
    return math.log(p / (1 - p))


def fit_logistic(X: list[list[float]], y: list[int], iters: int = 25, ridge: float = 1e-3) -> list[float]:
    """Newton-Raphson logistic regression (intercept included in X)."""
    k = len(X[0])
    b = [0.0] * k
    for _ in range(iters):
        g = [0.0] * k
        H = [[ridge * (i == j) for j in range(k)] for i in range(k)]
        for x, t in zip(X, y):
            p = 1 / (1 + math.exp(-max(min(sum(bi * xi for bi, xi in zip(b, x)), 30), -30)))
            for i in range(k):
                g[i] += (t - p) * x[i] - ridge * b[i] / len(X)
                for j in range(k):
                    H[i][j] += p * (1 - p) * x[i] * x[j]
        step = solve(H, g)
        b = [bi + si for bi, si in zip(b, step)]
        if max(abs(s) for s in step) < 1e-8:
            break
    return b


def solve(A: list[list[float]], v: list[float]) -> list[float]:
    n = len(v)
    M = [row[:] + [v[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c and M[c][c]:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] if M[i][i] else 0.0 for i in range(n)]


def repeat_test(rows: list[dict]) -> list[dict]:
    out = []
    for s in SNAPS:
        pairs = sorted((r for r in rows if r["last_hit"] is not None and two_sided(r[s])
                        and round(r[s]["ask"] - r[s]["bid"], 6) <= TIGHT), key=lambda r: r["start"])
        for r in pairs:
            r["_mid"] = (r[s]["bid"] + r[s]["ask"]) / 2
        # persistence table
        for lh in (1, 0):
            g = [r for r in pairs if r["last_hit"] == lh]
            if g:
                gap = ci([(r["event"], r["win"] - r["_mid"]) for r in g])
                out.append({"snapshot": s, "row": f"last quarter {'hit' if lh else 'missed'}", "n": len(g),
                            "events": gap["events"], "avg_mid": sum(r["_mid"] for r in g) / len(g),
                            "settled_yes": sum(r["win"] for r in g) / len(g),
                            "gap": gap["mean"], "lo": gap["lo"], "hi": gap["hi"]})
        # walk-forward predictors
        scored = []
        dates = sorted({r["date"] for r in pairs})
        for d in dates:
            past = [r for r in pairs if r["date"] < d]
            today = [r for r in pairs if r["date"] == d]
            hist = blend = None
            if len(past) >= 100:
                rate = {lh: (sum(r["win"] for r in past if r["last_hit"] == lh) + 1)
                        / (sum(1 for r in past if r["last_hit"] == lh) + 2) for lh in (0, 1)}
                hist = rate
            if len(past) >= 200:
                blend = fit_logistic([[1, _logit(r["_mid"]), r["last_hit"]] for r in past], [r["win"] for r in past])
            for r in today:
                if hist is None or blend is None:
                    continue
                pb = 1 / (1 + math.exp(-(blend[0] + blend[1] * _logit(r["_mid"]) + blend[2] * r["last_hit"])))
                scored.append((r, r["_mid"], hist[r["last_hit"]], pb))
        if not scored:
            continue
        bm = [(r["event"], (pm - r["win"]) ** 2) for r, pm, ph, pb in scored]
        for name, idx in (("history", 2), ("blend", 3)):
            diff = ci([(x[0]["event"], (x[idx] - x[0]["win"]) ** 2 - (x[1] - x[0]["win"]) ** 2) for x in scored])
            out.append({"snapshot": s, "row": f"Brier {name} minus market", "n": diff["n"], "events": diff["events"],
                        "market_brier": sum(v for _, v in bm) / len(bm),
                        "gap": diff["mean"], "lo": diff["lo"], "hi": diff["hi"]})
        full = fit_logistic([[1, _logit(r["_mid"]), r["last_hit"]] for r in pairs], [r["win"] for r in pairs])
        out.append({"snapshot": s, "row": "full-sample logistic coefs (intercept, logit mid, last_hit)",
                    "n": len(pairs), "coefs": [round(c, 3) for c in full]})
    return out


# ------------------------------------------------------------------- rules

def rules_template(text: str) -> str:
    """rules_secondary with the company name and boilerplate removed, whitespace collapsed."""
    t = (text or "").split("Kalshi is not affiliated")[0]
    t = re.sub(r"(?s)\b(Video|video|transcripts) of (?:the )?.*? earnings call", r"\1 of <co> earnings call", t)
    return " ".join(t.split())


def rules_census(rows: list[dict]) -> dict:
    tmpl = Counter()
    span: dict[str, tuple[str, str]] = {}
    for r in rows:
        t = rules_template(r["rules2"])
        tmpl[t] += 1
        a, b = span.get(t, (r["date"], r["date"]))
        span[t] = (min(a, r["date"]), max(b, r["date"]))
    return {"templates": [{"n": n, "first": span[t][0], "last": span[t][1], "text": t}
                          for t, n in tmpl.most_common(12)],
            "n_templates": len(tmpl),
            "count_threshold_markets": sum(r["n_min"] >= 2 for r in rows),
            "count_thresholds": dict(Counter(r["n_min"] for r in rows)),
            "alternatives_markets": sum(r["alternatives"] for r in rows),
            "multiword_markets": sum(r["multiword"] for r in rows)}


def write(path: Path, rows: list[dict]) -> None:
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def pct(x):
    return "" if x is None else f"{100 * x:+.1f}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=DIR)
    args = ap.parse_args(argv)
    markets, ms = load(args.dir)
    rows, info = build(markets, ms)
    print(json.dumps(info, indent=1))
    print("types:", Counter(r["type"] for r in rows), "dates", min(r["date"] for r in rows), max(r["date"] for r in rows))
    print("companies:", len({r["company"] for r in rows}))

    liq = liquidity(rows)
    write(args.dir / "liquidity.csv", liq)
    for x in liq:
        print(x)
    cal = calibration(rows)
    write(args.dir / "calibration.csv", cal)
    print("\nsnap  group                              n   ev  ask   bid   won | YES gap [CI]  net | NO gap [CI]  net")
    for c in cal:
        if c.get("yes_gap_n"):
            print(f"{c['snapshot']} {c['group'][:34]:34} {c['yes_gap_n']:5} {c['yes_gap_events']:4} "
                  f"{100*c['avg_ask']:5.1f} {100*c['avg_bid']:5.1f} {100*c['settled_yes']:5.1f} | "
                  f"{pct(c['yes_gap_mean'])} [{pct(c['yes_gap_lo'])},{pct(c['yes_gap_hi'])}] {pct(c['yes_net_mean'])} | "
                  f"{pct(c['no_gap_mean'])} [{pct(c['no_gap_lo'])},{pct(c['no_gap_hi'])}] {pct(c['no_net_mean'])} "
                  f"[{pct(c['no_net_lo'])},{pct(c['no_net_hi'])}]")
    rep = repeat_test(rows)
    write(args.dir / "repeat_test.csv", rep)
    print()
    for x in rep:
        print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in x.items()})
    rc = rules_census(rows)
    (args.dir / "rules_census.json").write_text(json.dumps(rc, indent=1))
    print("\nrules templates:", rc["n_templates"], "count thresholds:", rc["count_thresholds"],
          "alternatives:", rc["alternatives_markets"], "multiword:", rc["multiword_markets"])
    for t in rc["templates"][:8]:
        print(f"  {t['n']:6} {t['first']}..{t['last']}  {t['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
