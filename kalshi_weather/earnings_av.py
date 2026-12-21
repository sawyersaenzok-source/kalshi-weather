"""Gate 1: do Alpha Vantage transcripts reproduce Kalshi's settled results? (20 calls only.)

Needs ALPHAVANTAGE_API_KEY in .env. The key is never printed or logged; any text shown
from a response has it redacted. Free tier: 25 requests a day, so this makes at most
1 probe + 20 calls. If the probe's answer mentions "premium", it stops: no paid plan.

Settings fixed 2026-12-20, before any Alpha Vantage request:

  Probe      EARNINGS_CALL_TRANSCRIPT for the first of the 20 calls below. Works = a
             non-empty `transcript` list. Any "premium" message = stop.
  Calls      the 20 most recent calls with a call start before 2026-12-15, among calls
             earnings_analysis uses, at companies whose SEC fiscalYearEnd is 1231 (from the
             Check B submissions cache), one call per company, at least 8 word markets.
  Quarter    the calendar quarter that ended before the call date (Oct 2026 -> 2026Q3,
             Feb 2027 -> 2026Q4).
  Speakers   every transcript segment except those whose title contains "analyst"
             (Kalshi counts any company representative, including the operator).
  Matching   earnings_8k.count_word (Kalshi's word-form rules); a "(N+ times)" word needs N.
  Pass       at least 95% of the 20 calls' word markets agree with Kalshi's result.
             Disagreements are listed for reading. Kalshi settles on video, so some
             disagreement is expected even with a perfect transcript.

Transcripts are saved to data/earnings/transcripts_av/ (gitignored) for this check only.

    python -m kalshi_weather.earnings_av
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

from kalshi_weather.earnings_8k import count_word
from kalshi_weather.earnings_analysis import DIR, build, load

URL = "https://www.alphavantage.co/query"
CUTOFF = datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp()
N_CALLS, MIN_WORDS, PASS = 20, 8, 0.95
SPACING = 15.0


def prior_quarter(ts: float) -> str:
    d = datetime.fromtimestamp(ts, timezone.utc)
    q = (d.month - 1) // 3
    return f"{d.year - 1}Q4" if q == 0 else f"{d.year}Q{q}"


def pick_calls(rows: list[dict], fye: dict[str, str]) -> list[tuple[str, str, float, list[dict]]]:
    ev = defaultdict(list)
    for r in rows:
        ev[r["event"]].append(r)
    cands = sorted(((rs[0]["start"], e, rs[0]["company"], rs) for e, rs in ev.items()
                    if rs[0]["start"] < CUTOFF and len(rs) >= MIN_WORDS and fye.get(rs[0]["company"]) == "1231"),
                   reverse=True)
    out, seen = [], set()
    for start, e, co, rs in cands:
        if co in seen:
            continue
        seen.add(co)
        out.append((e, co, start, rs))
        if len(out) == N_CALLS:
            break
    return out


def company_text(transcript: list[dict]) -> str:
    return " ".join(seg.get("content", "") for seg in transcript if "analyst" not in (seg.get("title") or "").lower())


def fiscal_year_ends(d: Path) -> dict[str, str]:
    tick = json.loads((d / "sec" / "company_tickers.json").read_text())
    out = {}
    for v in tick.values():
        p = d / "sec" / f"sub_{int(v['cik_str']):010d}.json"
        if p.exists():
            out[v["ticker"].upper()] = json.loads(p.read_text()).get("fiscalYearEnd") or ""
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=DIR)
    args = ap.parse_args(argv)
    load_dotenv()
    key = os.environ.get("ALPHAVANTAGE_API_KEY", "").strip().strip('"')
    if not key:
        print("ALPHAVANTAGE_API_KEY is not in .env; nothing was requested.")
        return 2
    redact = lambda s: str(s).replace(key, "<key>")
    markets, ms = load(args.dir)
    rows, _ = build(markets, ms)
    calls = pick_calls(rows, fiscal_year_ends(args.dir))
    if len(calls) < N_CALLS:
        print(f"only {len(calls)} eligible calls; run earnings_8k --download first")
        return 2
    out_dir = args.dir / "transcripts_av"
    out_dir.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers["User-Agent"] = "kalshi-weather-paper-bot/0.1 (research)"
    results, mismatches = [], []
    for i, (e, co, start, rs) in enumerate(calls):
        q = prior_quarter(start)
        p = out_dir / f"{co}_{q}.json"
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
        else:
            if i:
                time.sleep(SPACING)
            r = session.get(URL, params={"function": "EARNINGS_CALL_TRANSCRIPT", "symbol": co, "quarter": q,
                                         "apikey": key}, timeout=60)
            data = r.json()
            msg = " ".join(str(data.get(k, "")) for k in ("Information", "Note", "Error Message"))
            if "premium" in msg.lower():
                print(f"STOP: the transcript endpoint needs a premium plan: {redact(msg)[:300]}")
                return 3
            if not data.get("transcript"):
                print(f"{'PROBE FAILED' if i == 0 else 'no transcript'} for {co} {q}: "
                      f"{redact(msg or list(data))[:300]}")
                if i == 0 or "limit" in msg.lower() or "rate" in msg.lower():
                    return 4
                results.append({"event": e, "company": co, "quarter": q, "markets": 0, "agree": 0})
                continue
            p.write_text(json.dumps(data), encoding="utf-8")
            if i == 0:
                print(f"probe OK: {co} {q}, {len(data['transcript'])} segments (free tier works)")
        text = company_text(data["transcript"])
        agree = 0
        for r in rs:
            said = int(count_word(r["base"], text) >= r["n_min"])
            if said == r["win"]:
                agree += 1
            else:
                mismatches.append({"call": e, "word": r["word"], "kalshi": r["win"], "transcript": said,
                                   "count": count_word(r["base"], text)})
        results.append({"event": e, "company": co, "quarter": q, "markets": len(rs), "agree": agree})
        print(f"{e:36} {q} {agree}/{len(rs)} agree")
    n, a = sum(x["markets"] for x in results), sum(x["agree"] for x in results)
    verdict = "PASS" if n and a / n >= PASS else "FAIL"
    summary = {"calls": len(results), "markets": n, "agree": a, "share": a / n if n else None, "verdict": verdict,
               "results": results, "mismatches": mismatches}
    (args.dir / "gate1_agreement.json").write_text(json.dumps(summary, indent=1))
    print(f"\n{a}/{n} markets agree ({100 * a / max(n, 1):.1f}%): {verdict} (pass mark {100 * PASS:.0f}%)")
    for m in mismatches:
        print(f"  {m['call']:36} {m['word'][:40]:40} Kalshi {'YES' if m['kalshi'] else 'NO '} "
              f"transcript count {m['count']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
