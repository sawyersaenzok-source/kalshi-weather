"""Check B: does "the word is in the 8-K earnings release" predict settlement beyond the price?

Sources: SEC EDGAR (read-only; fair access: at most 5 requests/second here, under SEC's
10/second limit; User-Agent from SEC_USER_AGENT in .env, never printed or committed) and
Kalshi 1-minute candles (public). Cached under data/earnings/sec/ and data/earnings/candles_1m/.

Settings fixed 2026-12-20, before any SEC request or result:

  Calls      the calls earnings_analysis uses (milestone start, timing check).
  CIK        SEC's company_tickers.json, by the call's company ticker. Calls whose
             ticker isn't listed (foreign filers with no 8-K, private names) are skipped.
  Release    the company's 8-K whose `items` include 2.02, accepted within 4 days before
             the call start. The latest one accepted before the start is used. If the
             only 2.02 8-K within [start - 4 d, start + 1 d] was accepted at or after the
             start, the call is skipped ("8-K after the call started").
  Text       the filing's EX-99.1 document (from the filing index); if there's none, its
             first EX-99* document. HTML tags and entities are stripped.
  In release Kalshi's word-form rules (contract terms): case-insensitive, the word (or
             any "/" alternative) as a standalone unit, not inside a longer word; spaces
             and hyphens count as separators; plural and possessive forms count
             (s, es, 's, s', and y -> ies); other inflections don't. Words with a count
             ("3+ times") need that many matches. A release is a proxy: Kalshi settles on
             what is *said* on the call.
  Price      last 1-minute candle ending at or before acceptance + 5 minutes, at most
             60 minutes old. The snapshot must be before the call start. Quotes: two-sided
             with a spread of 10c or less; the midpoint is the market's probability.
  Test       walk-forward, like the repeat-word test:
               market   the midpoint
               blend    logistic regression of settled YES on logit(mid) and in_release,
                        fitted on earlier call dates only (needs 200 earlier quotes)
             Brier difference (blend - market), 95% interval from 2,000 resamples of whole
             calls. "Predicts beyond the price" = the interval is below zero.
             Also reported: settled YES rate vs midpoint by in_release, and all of it for
             the early and late half (split at the median call date among scored calls).

    python -m kalshi_weather.earnings_8k --download
    python -m kalshi_weather.earnings_8k
    python -m kalshi_weather.earnings_8k --posthoc   (breakdown added after the main result)
"""

from __future__ import annotations

import argparse
import gzip
import html
import json
import logging
import math
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

from kalshi_weather.earnings_analysis import (DIR, TIGHT, _logit, build, ci, fee, fit_logistic, load, two_sided,
                                              write)
from kalshi_weather.history import KalshiClient

log = logging.getLogger("kalshi_weather.earnings_8k")
SEC_MIN_INTERVAL = 0.2
BEFORE, AFTER = 4 * 86400, 86400
LAG = 5 * 60
STALE_1M = 3600


# ------------------------------------------------------------------- matching

def word_pattern(base: str) -> re.Pattern:
    """Regex for a Kalshi word key (lowercased, '/' alternatives) under the word-form rules."""
    alts = []
    for alt in base.split("/"):
        alt = alt.strip()
        if not alt:
            continue
        parts = [re.escape(p) for p in re.split(r"[\s\-]+", alt)]
        body = r"[\s\-]+".join(parts)
        last = alt.split()[-1] if alt.split() else alt
        tails = [r"(?:'s|’s|s'|s’|s|es)?"]
        if len(last) > 1 and last[-1] == "y" and last[-2] not in "aeiou":
            alts.append(body[:-1] + r"ies(?:'|’)?")
        alts.append(body + tails[0])
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(alts) + r")(?![A-Za-z0-9])", re.I)


def count_word(base: str, text: str) -> int:
    return len(word_pattern(base).findall(text))


def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return " ".join(html.unescape(s).replace("\xa0", " ").split())


# ------------------------------------------------------------------ SEC client

class SecClient:
    def __init__(self, user_agent: str):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
        self._last = 0.0

    def get(self, url: str) -> requests.Response:
        delay = 2.0
        for attempt in range(6):
            wait = SEC_MIN_INTERVAL - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            r = self.s.get(url, timeout=30)
            if r.status_code in (429, 503) or r.status_code >= 500:
                log.warning("SEC HTTP %s on %s; waiting %.0fs", r.status_code, url, delay)
                time.sleep(delay)
                delay *= 2
                continue
            r.raise_for_status()
            return r
        r.raise_for_status()
        return r


def cached(path: Path, fetch) -> str:
    if path.exists():
        return path.read_text(encoding="utf-8")
    text = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text


def iso_ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def pick_release(filings: list[dict], start: float) -> tuple[dict | None, str]:
    """(filing, status). filings: dicts with acceptance (epoch), items, accession, primary."""
    near = [f for f in filings if "2.02" in f["items"] and start - BEFORE <= f["acceptance"] <= start + AFTER]
    before = [f for f in near if f["acceptance"] < start]
    if before:
        return max(before, key=lambda f: f["acceptance"]), "ok"
    return None, ("8-K after call start" if near else "no 2.02 8-K")


def submissions_filings(sub: dict) -> list[dict]:
    rec = sub.get("filings", {}).get("recent", {})
    out = []
    for i, form in enumerate(rec.get("form", [])):
        if form not in ("8-K", "8-K/A"):
            continue
        out.append({"form": form, "accession": rec["accessionNumber"][i], "items": rec["items"][i] or "",
                    "acceptance": iso_ts(rec["acceptanceDateTime"][i]), "primary": rec["primaryDocument"][i]})
    return out


EX_ROW_RE = re.compile(r'(?is)href="([^"]+)"[^>]*>[^<]*</a>\s*</td>\s*<td[^>]*>\s*(EX-99[^<\s]*)')


def exhibit_url(index_html: str) -> str | None:
    rows = [(h.replace("/ix?doc=", ""), t.upper()) for h, t in EX_ROW_RE.findall(index_html)]
    for h, t in rows:
        if t in ("EX-99.1", "EX-99.01", "EX-99"):
            return h
    return rows[0][0] if rows else None


def download_sec(rows: list[dict], d: Path, ua: str) -> list[dict]:
    sec = SecClient(ua)
    root = d / "sec"
    tick = json.loads(cached(root / "company_tickers.json",
                             lambda: sec.get("https://www.sec.gov/files/company_tickers.json").text))
    cik = {v["ticker"].upper(): int(v["cik_str"]) for v in tick.values()}
    calls = {}
    for r in rows:
        calls.setdefault(r["event"], (r["company"], r["start"]))
    out = []
    for i, (ev, (co, start)) in enumerate(sorted(calls.items(), key=lambda kv: kv[1][1]), 1):
        c = cik.get(co.replace(".", "-")) or cik.get(co)
        rec = {"event": ev, "company": co, "start": start, "cik": c, "status": "", "acceptance": None,
               "accession": "", "exhibit": ""}
        if c is None:
            rec["status"] = "no CIK"
            out.append(rec)
            continue
        sub = json.loads(cached(root / f"sub_{c:010d}.json",
                                lambda: sec.get(f"https://data.sec.gov/submissions/CIK{c:010d}.json").text))
        f, status = pick_release(submissions_filings(sub), start)
        rec["status"] = status
        if f:
            acc = f["accession"].replace("-", "")
            base = f"https://www.sec.gov/Archives/edgar/data/{c}/{acc}/"
            idx = cached(root / "index" / f"{acc}.htm", lambda: sec.get(base + f"{f['accession']}-index.htm").text)
            href = exhibit_url(idx)
            rec.update(acceptance=f["acceptance"], accession=f["accession"])
            if href is None:
                rec["status"] = "no EX-99 exhibit"
            else:
                url = "https://www.sec.gov" + href if href.startswith("/") else base + href
                rec["exhibit"] = url
                cached(root / "exhibits" / f"{acc}.txt", lambda: html_to_text(sec.get(url).text))
        out.append(rec)
        if i % 50 == 0:
            log.info("SEC %d/%d calls", i, len(calls))
    (root / "releases.json").write_text(json.dumps(out, indent=1))
    return out


# --------------------------------------------------------------- 1-min candles

def candle_close(c: dict, side: str):
    x = c.get(side) or {}
    return x.get("close_dollars", x.get("close"))


def batch_candles(client: KalshiClient, tickers: list[str], lo: int, hi: int) -> dict[str, list]:
    """One request for a whole call. The live endpoint leaves out markets past the historical cutoff."""
    j = client.get("/markets/candlesticks", {"market_tickers": ",".join(tickers), "start_ts": lo, "end_ts": hi,
                                             "period_interval": 1})
    return {m["market_ticker"]: m.get("candlesticks", []) for m in j.get("markets", [])}


def download_candles_1m(rows: list[dict], rel: dict[str, dict], d: Path) -> None:
    client = KalshiClient(min_interval=0.25)  # two runs at once hit HTTP 429
    cutoff = iso_ts(client.get("/historical/cutoff")["market_settled_ts"])
    out_dir = d / "candles_1m"
    out_dir.mkdir(parents=True, exist_ok=True)
    by_event = defaultdict(list)
    for r in rows:
        if rel.get(r["event"], {}).get("status") == "ok":
            by_event[r["event"]].append(r)
    for i, (ev, rs) in enumerate(sorted(by_event.items()), 1):
        p = out_dir / f"{ev}.json.gz"
        if p.exists():
            continue
        a = int(rel[ev]["acceptance"])
        lo, hi = a + LAG - STALE_1M - 60, a + LAG + 60
        data = {}
        batch = batch_candles(client, [r["ticker"] for r in rs], lo, hi) if a >= cutoff - 7 * 86400 else {}
        for r in rs:
            if r["ticker"] in batch:
                data[r["ticker"]] = [[int(c["end_period_ts"]), candle_close(c, "yes_bid"), candle_close(c, "yes_ask")]
                                     for c in batch[r["ticker"]]]
                continue
            cs = []
            for path in (f"/historical/markets/{r['ticker']}/candlesticks",
                         f"/series/{r['series']}/markets/{r['ticker']}/candlesticks"):
                try:
                    cs = client.get(path, {"start_ts": lo, "end_ts": hi, "period_interval": 1}).get("candlesticks", [])
                except requests.HTTPError as e:
                    if e.response is not None and e.response.status_code in (400, 404):
                        continue
                    raise
                if cs:
                    break
            data[r["ticker"]] = [[int(c["end_period_ts"]), candle_close(c, "yes_bid"), candle_close(c, "yes_ask")]
                                 for c in cs]
        tmp = p.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(data, f)
        tmp.replace(p)
        if i % 25 == 0:
            log.info("1-min candles %d/%d calls", i, len(by_event))


# -------------------------------------------------------------------- analysis

def quote_1m(cs: list[list], t: float):
    best = None
    for c in sorted(cs):
        if c[0] <= t:
            best = c
    if best is None or t - best[0] > STALE_1M or best[1] in (None, "") or best[2] in (None, ""):
        return None
    return {"bid": float(best[1]), "ask": float(best[2]), "ts": best[0]}


def scored_rows(rows: list[dict], rel: dict[str, dict], d: Path) -> tuple[list[dict], Counter]:
    info = Counter()
    texts, candles = {}, {}
    out = []
    for r in rows:
        x = rel.get(r["event"])
        if not x or x["status"] != "ok":
            continue
        t = x["acceptance"] + LAG
        if t >= r["start"]:
            info["snapshot not before call start"] += 1
            continue
        acc = x["accession"].replace("-", "")
        if acc not in texts:
            p = d / "sec" / "exhibits" / f"{acc}.txt"
            texts[acc] = p.read_text(encoding="utf-8") if p.exists() else None
        if not texts[acc]:
            info["no exhibit text"] += 1
            continue
        if r["event"] not in candles:
            p = d / "candles_1m" / f"{r['event']}.json.gz"
            candles[r["event"]] = json.load(gzip.open(p, "rt", encoding="utf-8")) if p.exists() else {}
        q = quote_1m(candles[r["event"]].get(r["ticker"], []), t)
        if not (two_sided(q) and round(q["ask"] - q["bid"], 6) <= TIGHT):
            info["no tight quote at acceptance + 5 min"] += 1
            continue
        out.append({**r, "mid": (q["bid"] + q["ask"]) / 2, "bid": q["bid"], "ask": q["ask"],
                    "after_release": q["ts"] > x["acceptance"],
                    "in_release": int(count_word(r["base"], texts[acc]) >= r["n_min"])})
    return out, info


def walk_forward(pairs: list[dict], label: str) -> list[dict]:
    out = []
    for flag in (1, 0):
        g = [r for r in pairs if r["in_release"] == flag]
        if g:
            gap = ci([(r["event"], r["win"] - r["mid"]) for r in g])
            out.append({"set": label, "row": f"in release = {flag}", "n": len(g), "calls": gap["events"],
                        "avg_mid": sum(r["mid"] for r in g) / len(g), "settled_yes": sum(r["win"] for r in g) / len(g),
                        "gap": gap["mean"], "lo": gap["lo"], "hi": gap["hi"]})
    pairs = sorted(pairs, key=lambda r: r["start"])
    scored = []
    for dt in sorted({r["date"] for r in pairs}):
        past = [r for r in pairs if r["date"] < dt]
        if len(past) < 200:
            continue
        b = fit_logistic([[1, _logit(r["mid"]), r["in_release"]] for r in past], [r["win"] for r in past])
        for r in pairs:
            if r["date"] == dt:
                pb = 1 / (1 + math.exp(-(b[0] + b[1] * _logit(r["mid"]) + b[2] * r["in_release"])))
                scored.append((r, pb))
    if scored:
        diff = ci([(r["event"], (pb - r["win"]) ** 2 - (r["mid"] - r["win"]) ** 2) for r, pb in scored])
        mb = sum((r["mid"] - r["win"]) ** 2 for r, _ in scored) / len(scored)
        out.append({"set": label, "row": "Brier blend minus market (walk-forward)", "n": diff["n"],
                    "calls": diff["events"], "market_brier": mb, "gap": diff["mean"], "lo": diff["lo"], "hi": diff["hi"]})
    if len(pairs) >= 50:
        full = fit_logistic([[1, _logit(r["mid"]), r["in_release"]] for r in pairs], [r["win"] for r in pairs])
        out.append({"set": label, "row": "full-sample coefs (intercept, logit mid, in_release)", "n": len(pairs),
                    "coefs": [round(c, 3) for c in full]})
    return out


def analyse(scored: list[dict]) -> list[dict]:
    ev_dates = sorted({r["event"]: r["date"] for r in scored}.values())
    mid = ev_dates[len(ev_dates) // 2]
    return (walk_forward(scored, "all") + walk_forward([r for r in scored if r["date"] < mid], f"before {mid}")
            + walk_forward([r for r in scored if r["date"] >= mid], f"from {mid}"))


def posthoc(scored: list[dict]) -> list[dict]:
    """Added after seeing the main result, to explain it. Not a test."""
    ev_dates = sorted({r["event"]: r["date"] for r in scored}.values())
    cut = ev_dates[len(ev_dates) // 2]
    halves = [("all", lambda r: True), (f"before {cut}", lambda r: r["date"] < cut),
              (f"from {cut}", lambda r: r["date"] >= cut)]
    out = []

    # 1. How much of the blend's gain is the release, and how much is just lowering every YES price?
    #    Fits use every earlier call, so the late half has the early half behind it.
    preds = []
    for dt in sorted({r["date"] for r in scored}):
        past = [r for r in scored if r["date"] < dt]
        if len(past) < 200:
            continue
        y = [r["win"] for r in past]
        b0 = fit_logistic([[1, _logit(r["mid"])] for r in past], y)
        b1 = fit_logistic([[1, _logit(r["mid"]), r["in_release"]] for r in past], y)
        for r in scored:
            if r["date"] == dt:
                x = _logit(r["mid"])
                preds.append((r, 1 / (1 + math.exp(-(b0[0] + b0[1] * x))),
                              1 / (1 + math.exp(-(b1[0] + b1[1] * x + b1[2] * r["in_release"])))))
    for label, keep in halves:
        g = [t for t in preds if keep(t[0])]
        for name, f in (("price-only refit minus market", lambda r, a, b: (a - r["win"]) ** 2 - (r["mid"] - r["win"]) ** 2),
                        ("with release minus market", lambda r, a, b: (b - r["win"]) ** 2 - (r["mid"] - r["win"]) ** 2),
                        ("with release minus price-only refit", lambda r, a, b: (b - r["win"]) ** 2 - (a - r["win"]) ** 2)):
            out.append({"set": label, "row": f"Brier {name}", **ci([(r["event"], f(r, a, b)) for r, a, b in g])})

    # 2. One-contract taker P&L after fees on tradable quotes (mid 10-90c).
    trad = [r for r in scored if 0.10 <= r["mid"] <= 0.90]
    no = lambda r: r["bid"] - r["win"] - fee(1 - r["bid"])
    yes = lambda r: r["win"] - r["ask"] - fee(r["ask"])
    rules = [("NO, word absent", 0, no, None), ("YES, word present", 1, yes, None), ("NO, word present", 1, no, None),
             ("NO, word absent, quote newer than release", 0, no, True),
             ("YES, word present, quote newer than release", 1, yes, True)]
    for label, keep in halves:
        for name, flag, f, fresh in rules:
            g = [r for r in trad if keep(r) and r["in_release"] == flag and (fresh is None or r["after_release"])]
            out.append({"set": label, "row": f"net P&L: {name}", **ci([(r["event"], f(r)) for r in g])})
        g = [r for r in trad if keep(r) and r["in_release"] == 0 and r["after_release"] and r["n_min"] == 1]
        out.append({"set": label, "row": "net P&L: proposed Gate 2 primary (as above, no count words)",
                    **ci([(r["event"], no(r)) for r in g])})
        for wt in ("repeat", "new", "first"):
            g = [r for r in trad if keep(r) and r["in_release"] == 0 and r["type"] == wt]
            out.append({"set": label, "row": f"net P&L: NO, word absent, {wt} words", **ci([(r["event"], no(r)) for r in g])})
    out.append({"set": "all", "row": "share of quotes newer than the release", "n": len(trad),
                "mean": sum(r["after_release"] for r in trad) / len(trad)})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--posthoc", action="store_true", help="breakdown added after the main result")
    ap.add_argument("--dir", type=Path, default=DIR)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    markets, ms = load(args.dir)
    rows, _ = build(markets, ms)
    if args.download:
        load_dotenv()
        ua = os.environ.get("SEC_USER_AGENT", "").strip().strip('"')
        if "@" not in ua:
            print("SEC_USER_AGENT (name and email) is missing from .env; stopping before any SEC request.")
            return 2
        rel_list = download_sec(rows, args.dir, ua)
        download_candles_1m(rows, {x["event"]: x for x in rel_list}, args.dir)
    rel_list = json.loads((args.dir / "sec" / "releases.json").read_text())
    rel = {x["event"]: x for x in rel_list}
    print("release status by call:", dict(Counter(x["status"] for x in rel_list)))
    lags = sorted((x["start"] - x["acceptance"]) / 60 for x in rel_list if x["status"] == "ok")
    if lags:
        print(f"minutes from acceptance to call start: median {lags[len(lags)//2]:.0f}, "
              f"10th pct {lags[len(lags)//10]:.0f}, 90th pct {lags[9*len(lags)//10]:.0f}")
    scored, info = scored_rows(rows, rel, args.dir)
    print("skips:", dict(info), "scored quotes:", len(scored), "calls:", len({r["event"] for r in scored}),
          "in release:", sum(r["in_release"] for r in scored))
    table = analyse(scored)
    write(args.dir / "release_check.csv", table)
    if args.posthoc:
        table = posthoc(scored)
        write(args.dir / "release_check_posthoc.csv", table)
    for t in table:
        print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in t.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
