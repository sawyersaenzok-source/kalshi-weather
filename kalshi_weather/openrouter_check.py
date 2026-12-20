"""OpenRouter token totals: does the free API work, and does it reproduce Kalshi's settlements?

READ-ONLY. Kalshi: public market data only, never order endpoints. OpenRouter: the
documented datasets endpoint only (GET /api/v1/datasets/rankings-daily, CC BY 4.0,
limit 30 requests/minute and 500/day); its terms forbid scraping the website.
The key is read from OPENROUTER_API_KEY in .env and never printed or saved.

  --probe   ONE request for one completed UTC day. Prints the HTTP status and
            OpenRouter's error message, if any. Saves the response body (public
            ranking data, no key) to data/openrouter/probe.json.
  --gate1   One request per settled Kalshi event (weekly KXTOKENUSE, 4-week
            KXTOKENUSEM): sum of all daily rows (top 50 models + "other") over the
            event's UTC days, compared with Kalshi's expiration_value.

Gate 1, fixed before any API call:
  * PASS only if (a) for every event the API total falls on the same side of
    every one of that event's strikes as Kalshi's settled value, and (b) the
    median absolute relative difference is at most 1%. Kalshi values written as
    whole trillions ("166T") count as matching within 0.5T.
  * Differences are reported per event; OpenRouter may have revised old days since.

    python -m kalshi_weather.openrouter_check --probe
    python -m kalshi_weather.openrouter_check --gate1
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

from kalshi_weather.history import USER_AGENT, KalshiClient, fetch_settled_markets, market_date

URL = "https://openrouter.ai/api/v1/datasets/rankings-daily"
OUT = Path("data/openrouter")
SERIES = ["KXTOKENUSE", "KXTOKENUSEM"]
_RANGE_RE = re.compile(r"\b([A-Z][a-z]{2}) (\d{1,2})\s*\W\s*(?:([A-Z][a-z]{2}) )?(\d{1,2})(?:, (\d{4}))?")


def api_key() -> str | None:
    load_dotenv()
    k = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    return k or None


def get(key: str, params: dict) -> requests.Response:
    return requests.get(URL, params=params, timeout=60,
                        headers={"Authorization": f"Bearer {key}", "User-Agent": USER_AGENT})


def error_message(r: requests.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:300]
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err)[:300]
    return str(err or "")[:300]


def classify(status: int) -> str:
    if status == 200:
        return "WORKS with this key"
    if status == 402:
        return "NEEDS CREDIT (402 Payment Required)"
    if status in (401, 403):
        return "REFUSED: key invalid or not allowed (check the key; may also mean credit is required)"
    if status == 429:
        return "RATE LIMITED: try again later"
    return f"UNEXPECTED status {status}"


# ------------------------------------------------------------ Kalshi side

def event_days(rules: str, event_ticker: str) -> tuple[date, date] | None:
    """First and last UTC day the event covers, from the rules ('Dec 14–20, 2026',
    '(Nov 30–Dec 27)'). The year comes from the rules or the ticker."""
    r = " ".join((rules or "").split())
    tk = market_date(event_ticker)
    m = _RANGE_RE.search(r[r.find("for "):] if "for " in r else r)
    if not m or not tk:
        return None
    mon1, d1, mon2, d2, yr = m.groups()
    year = int(yr) if yr else tk.year
    end = datetime.strptime(f"{mon2 or mon1} {d2} {year}", "%b %d %Y").date()
    start = datetime.strptime(f"{mon1} {d1} {year}", "%b %d %Y").date()
    if start > end:  # range crosses New Year
        start = start.replace(year=year - 1)
    return start, end


def parse_value(v: str) -> tuple[float, bool] | None:
    """Kalshi's expiration_value in trillions, and whether it was rounded to a whole T."""
    v = (v or "").strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(T?)", v)
    if not m:
        return None
    x = float(m.group(1))
    return x, ("." not in m.group(1))


def kalshi_events(client: KalshiClient, since: datetime) -> list[dict]:
    ev: dict[str, dict] = {}
    for s in SERIES:
        for m, _ in fetch_settled_markets(client, s, since):
            if m.get("result") not in ("yes", "no"):
                continue
            e = ev.setdefault(m["event_ticker"], {"event": m["event_ticker"], "series": s, "strikes": [],
                                                  "values": set(), "rules": m.get("rules_primary", "")})
            e["strikes"].append((float(m["floor_strike"]), m["result"]))
            if m.get("expiration_value"):
                e["values"].add(m["expiration_value"])
    out = []
    for e in sorted(ev.values(), key=lambda e: e["event"]):
        days = event_days(e["rules"], e["event"])
        vals = [parse_value(v) for v in e["values"]]
        vals = [v for v in vals if v]
        out.append({**e, "days": days, "value": vals[0] if len(vals) == 1 else None, "n_values": len(vals)})
    return out


# -------------------------------------------------------- OpenRouter side

def rows_of(body) -> list[dict]:
    if isinstance(body, list):
        return body
    for k in ("data", "rows", "results"):
        if isinstance(body, dict) and isinstance(body.get(k), list):
            return body[k]
    raise ValueError(f"no row list in response; top-level keys: {list(body)[:10]}")


def row_tokens(r: dict) -> float:
    for k in ("total_tokens", "tokens", "total"):
        if r.get(k) is not None:
            return float(r[k])
    return float(r.get("prompt_tokens") or 0) + float(r.get("completion_tokens") or 0)


def api_total(key: str, start: date, end: date) -> tuple[float, int, str]:
    r = get(key, {"start_date": start.isoformat(), "end_date": end.isoformat(), "period": "day"})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {error_message(r)}")
    body = r.json()
    rows = rows_of(body)
    days = {str(x.get("date", ""))[:10] for x in rows}
    as_of = body.get("meta", {}).get("as_of", "") if isinstance(body, dict) else ""
    return sum(row_tokens(x) for x in rows) / 1e12, len(days), as_of


# ------------------------------------------------------------------- main

def probe(key: str) -> int:
    day = datetime.now(timezone.utc).date() - timedelta(days=2)
    r = get(key, {"start_date": day.isoformat(), "end_date": day.isoformat(), "period": "day"})
    print(f"Probe: GET rankings-daily for {day} -> HTTP {r.status_code}: {classify(r.status_code)}")
    if r.status_code != 200:
        print(f"  OpenRouter says: {error_message(r)}")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "probe.json").write_text(r.text, encoding="utf-8")
    body = r.json()
    rows = rows_of(body)
    print(f"  {len(rows)} rows; top-level keys {list(body) if isinstance(body, dict) else 'list'}; "
          f"row keys {sorted(rows[0]) if rows else []}")
    print(f"  total for the day: {sum(row_tokens(x) for x in rows) / 1e12:.3f}T  -> saved {OUT / 'probe.json'}")
    return 0


def gate1(key: str) -> int:
    client = KalshiClient(min_interval=0.4)
    events = kalshi_events(client, datetime(2025, 1, 1, tzinfo=timezone.utc))
    print(f"{len(events)} settled Kalshi events")
    rows, side_ok, rel = [], True, []
    for e in events:
        if not e["days"] or not e["value"]:
            print(f"  {e['event']}: skipped (days {e['days']}, {e['n_values']} distinct values)")
            continue
        (start, end), (kv, rounded) = e["days"], e["value"]
        tot, ndays, as_of = api_total(key, start, end)
        want = (end - start).days + 1
        diff = tot - kv
        close = abs(diff) <= 0.5 if rounded else True
        sides = all((tot > k) == (res == "yes") for k, res in e["strikes"])
        side_ok &= sides
        if not rounded:
            rel.append(abs(diff) / kv)
        rows.append({"event": e["event"], "start": start.isoformat(), "end": end.isoformat(),
                     "api_days": ndays, "days_expected": want, "kalshi": kv, "kalshi_rounded": rounded,
                     "api": round(tot, 6), "diff": round(diff, 6), "rel_diff": round(diff / kv, 5),
                     "same_side_all_strikes": sides, "within_half_T": close, "as_of": as_of})
        print(f"  {e['event']:22} {start}..{end} days {ndays}/{want}  Kalshi {kv:10.3f}{'T*' if rounded else 'T '} "
              f"API {tot:10.3f}T  diff {diff:+8.3f} ({100 * diff / kv:+.2f}%)  "
              f"{'same side' if sides else 'DIFFERENT SIDE'}")
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "gate1.json").open("w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1)
    med = statistics.median(rel) if rel else None
    rounded_ok = all(r["within_half_T"] for r in rows)
    ok = side_ok and med is not None and med <= 0.01
    print(f"\n* = Kalshi value rounded to whole T. Median |relative diff| on full-precision values: "
          f"{'n/a' if med is None else f'{100 * med:.2f}%'} ({len(rel)} events); rounded values within 0.5T: "
          f"{rounded_ok}; same side of every strike: {side_ok}")
    print(f"GATE 1: {'PASS' if ok else 'FAIL'}  -> {OUT / 'gate1.json'}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--probe", action="store_true")
    g.add_argument("--gate1", action="store_true")
    args = ap.parse_args(argv)
    key = api_key()
    if not key:
        print("OPENROUTER_API_KEY is not set in .env; nothing was requested.")
        return 2
    return probe(key) if args.probe else gate1(key)


if __name__ == "__main__":
    sys.exit(main())
