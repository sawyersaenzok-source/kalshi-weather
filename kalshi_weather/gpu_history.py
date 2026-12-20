"""Download settled Kalshi GPU compute-price markets (Ornn index) and their hourly candles.

Read-only: reuses history.py (public market-data endpoints, live + historical
merged by ticker). Never touches order endpoints.

Every series below names Ornn (dashboard.ornnai.com / data.ornn.com) as the
source in its rules. Chips: A100, H100, H200, B200, RTX 5090 (B100 and RTX PRO
6000 series exist but had no markets when written). Contract kinds, read from
rules_primary:
  point    "value ... is above $X on <date>" (W, MON; WS adds "at 4 PM ET")
  average  "average value ... is above $X in <Month YYYY>" (MS: mean of hourly values)
  by       "value ... is above $X by <date>" (MAX yearly, Q quarterly)

Outputs, in data/gpu/:
  <series>_<from>_<to>_markets.csv / _candles_1h.csv   (one pair per series)
  manifest.json                                         (resumable)
  ornn_settled.csv   one row per (index, settlement date, kind): Kalshi's
                     expiration_value plus the bounds the YES/NO results imply

    python -m kalshi_weather.gpu_history --since 2026-03-01
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from kalshi_weather.gas_history import _dec
from kalshi_weather.history import (CANDLE_COLUMNS, KalshiClient, candle_row, fetch_candles,
                                    fetch_settled_markets, market_date, parse_ts, write_csv)

CHIPS = ["A100", "H100", "H200", "B200", "RTX5090"]
KINDS = ["W", "WS", "MON", "MS", "MAX", "Q"]
EXTRA = ["B100MS", "B200AVGTEST", "B200TEST", "TESTB200", "RTXPRO6000W", "RTXPRO6000MON"]
SERIES = [f"KX{c}{k}" for c in CHIPS for k in KINDS] + [f"KX{e}" for e in EXTRA]
MAX_HOURS_PER_REQUEST = 4000  # single-market candle requests cap at ~5,000 periods

log = logging.getLogger("kalshi_weather.gpu_history")

GPU_MARKET_COLUMNS = [
    "series", "chip", "kind", "ticker", "event_ticker", "market_date", "settle_clock",
    "strike_type", "floor_strike", "cap_strike", "threshold", "yes_sub_title", "result",
    "expiration_value", "settlement_value_dollars", "open_time", "close_time",
    "expected_expiration_time", "settlement_ts", "volume_fp", "open_interest_fp",
    "last_price_dollars", "index_name", "settlement_source", "source_url",
    "rules_primary", "rules_secondary", "endpoint",
]

SETTLED_COLUMNS = ["index_name", "chip", "kind", "market_date", "value", "n_distinct_values",
                   "series_seen", "yes_lower_bound", "no_upper_bound", "consistent", "n_markets",
                   "n_scalar"]

_CHIP_RE = re.compile(r"^KX(A100|H100|H200|B200|B100|RTX5090|RTXPRO6000)")
_INDEX_RE = re.compile(r"\b(?:average )?value of (.+?) (?:is )?above", re.I)
_POINT_RE = re.compile(r"above \$?[\d.]+ on ([A-Z][a-z]{2}) (\d{1,2}), (\d{4})(?: at ([^,]+?))?,", re.I)
_BY_RE = re.compile(r"above \$?[\d.]+ by ([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", re.I)
_AVG_RE = re.compile(r"above \$?[\d.]+ in ([A-Z][a-z]+) (\d{4})", re.I)
_URL_RE = re.compile(r"\((https?://[^)]+)\)")


def chip(series: str) -> str:
    m = _CHIP_RE.match(series)
    return m.group(1) if m else ""


def index_name(rules: str) -> str:
    """'H100 SXM compute per hour', 'NVIDIA H100 compute per hour', ..."""
    m = _INDEX_RE.search(" ".join((rules or "").split()))
    return m.group(1).strip() if m else ""


def kind_and_date(rules: str, event_ticker: str) -> tuple[str, str, str]:
    """(kind, settlement date ISO, clock text) from the rules.

    For 'average' contracts the date is the month's last day.
    """
    r = " ".join((rules or "").split())
    if "average value" in r.lower():
        m = _AVG_RE.search(r)
        if m:
            first = datetime.strptime(f"{m.group(1)} 1 {m.group(2)}", "%B %d %Y").date()
            nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
            return "average", (nxt - timedelta(days=1)).isoformat(), ""
        return "average", "", ""
    m = _BY_RE.search(r)
    if m:
        d = datetime.strptime(" ".join(m.groups()), "%b %d %Y").date()
        return "by", d.isoformat(), ""
    m = _POINT_RE.search(r)
    if m:
        d = datetime.strptime(" ".join(m.groups()[:3]), "%b %d %Y").date()
        tk = market_date(event_ticker)
        if tk and tk != d:
            log.warning("%s: rules say %s, ticker says %s; using the rules", event_ticker, d, tk)
        return "point", d.isoformat(), (m.group(4) or "").strip()
    log.warning("%s: can't parse contract kind from rules %r", event_ticker, r[:140])
    return "", "", ""


def threshold(m: dict) -> Decimal | None:
    """Dollar strike for an 'above $X' contract; checked against yes_sub_title."""
    if m.get("strike_type") != "greater":
        log.warning("%s: strike_type %r (expected 'greater')", m.get("ticker"), m.get("strike_type"))
        return None
    thr = _dec(m.get("floor_strike"))
    nums = [Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", m.get("yes_sub_title") or "")]
    if thr is None or not nums or nums[-1] != thr:
        log.warning("%s: yes_sub_title %r disagrees with floor_strike %s",
                    m.get("ticker"), m.get("yes_sub_title"), m.get("floor_strike"))
    return thr


def gpu_market_row(m: dict, endpoint: str) -> dict:
    rules = m.get("rules_primary", "") or ""
    series = m["event_ticker"].split("-")[0]
    kind, d, clock = kind_and_date(rules, m["event_ticker"])
    thr = threshold(m)
    url = _URL_RE.search(m.get("rules_secondary") or "")
    src = "Ornn" if "ornn" in ((m.get("rules_secondary") or "") + rules).lower() else ""
    row = {c: m.get(c, "") for c in GPU_MARKET_COLUMNS}
    row.update(series=series, chip=chip(series), kind=kind, market_date=d, settle_clock=clock,
               threshold="" if thr is None else str(thr), index_name=index_name(rules),
               settlement_source=src, source_url=url.group(1) if url else "", endpoint=endpoint)
    return {k: ("" if v is None else v) for k, v in row.items()}


def fetch_candles_chunked(client: KalshiClient, series: str, m: dict, endpoint: str) -> list[dict]:
    """history.fetch_candles over windows short enough for the per-request cap."""
    start, end = parse_ts(m["open_time"]), parse_ts(m["close_time"])
    out: dict[int, dict] = {}
    lo = start
    while lo < end:
        hi = min(end, lo + timedelta(hours=MAX_HOURS_PER_REQUEST))
        part = dict(m, open_time=lo.isoformat(), close_time=hi.isoformat())
        for c in fetch_candles(client, series, part, endpoint):
            out[int(c["end_period_ts"])] = c
        lo = hi
    return [out[k] for k in sorted(out)]


def download_series(client: KalshiClient, series: str, since: datetime, out_dir: Path) -> dict:
    now = datetime.now(timezone.utc)
    markets = fetch_settled_markets(client, series, since)
    log.info("%d settled %s markets since %s", len(markets), series, since.date())
    rows = [gpu_market_row(m, ep) for m, ep in markets]
    suffix = f"{series.lower()}_{since:%Y%m%d}_{now:%Y%m%d}"
    markets_csv, candles_csv = out_dir / f"{suffix}_markets.csv", out_dir / f"{suffix}_candles_1h.csv"
    write_csv(markets_csv, GPU_MARKET_COLUMNS, rows)

    def candle_rows():
        for i, (m, ep) in enumerate(markets, 1):
            cs = fetch_candles_chunked(client, series, m, ep)
            if not cs:
                log.warning("%s: no candles", m["ticker"])
            if i % 50 == 0 or i == len(markets):
                log.info("%s candles %d/%d", series, i, len(markets))
            for c in cs:
                yield candle_row(m["ticker"], m["event_ticker"], c)

    n_candles = write_csv(candles_csv, CANDLE_COLUMNS, candle_rows())
    return {"markets_csv": str(markets_csv), "candles_csv": str(candles_csv),
            "n_markets": len(rows), "n_candles": n_candles}


def load_rows(manifest: dict) -> list[dict]:
    rows = []
    for s, info in manifest.items():
        if info.get("n_markets"):
            with Path(info["markets_csv"]).open(encoding="utf-8") as f:
                rows.extend(csv.DictReader(f))
    return rows


def ornn_settled(rows: list[dict]) -> list[dict]:
    """One row per (index_name, kind, date). value = most-reported expiration_value.

    Cross-check for 'strictly above' contracts: YES strikes below the value, NO
    strikes at or above it. Markets settled as 'scalar' (closed early, no value)
    are counted but give no bound.
    """
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        if r["market_date"] and r["result"]:
            groups[(r["index_name"], r["chip"], r["kind"], r["market_date"])].append(r)
    out = []
    for (idx, ch, kind, d), rs in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][3], kv[0][0])):
        vals: dict[Decimal, set] = defaultdict(set)
        for r in rs:
            v = _dec(r["expiration_value"])
            if v is not None and r["result"] in ("yes", "no"):
                vals[v].add(r["series"])
        yes = [Decimal(r["threshold"]) for r in rs if r["threshold"] and r["result"] == "yes"]
        no = [Decimal(r["threshold"]) for r in rs if r["threshold"] and r["result"] == "no"]
        lo, hi = (max(yes) if yes else None), (min(no) if no else None)
        value = max(vals.items(), key=lambda kv: len(kv[1]))[0] if vals else None
        ok = "" if value is None else ((lo is None or value > lo) and (hi is None or value <= hi))
        out.append({
            "index_name": idx, "chip": ch, "kind": kind, "market_date": d,
            "value": "" if value is None else str(value), "n_distinct_values": len(vals),
            "series_seen": "+".join(sorted({r["series"] for r in rs})),
            "yes_lower_bound": "" if lo is None else str(lo),
            "no_upper_bound": "" if hi is None else str(hi), "consistent": ok,
            "n_markets": len(rs), "n_scalar": sum(r["result"] == "scalar" for r in rs),
        })
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", type=date.fromisoformat, default=date(2026, 3, 1),
                    help="first settlement date to include (UTC)")
    ap.add_argument("--out-dir", type=Path, default=Path("data/gpu"))
    ap.add_argument("--series", nargs="*", default=SERIES)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    man_p = args.out_dir / "manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {}
    client = KalshiClient(min_interval=0.25)
    log.info("historical cutoff: %s", client.get("/historical/cutoff").get("market_settled_ts"))
    since = datetime(args.since.year, args.since.month, args.since.day, tzinfo=timezone.utc)
    for s in args.series:
        if s in man:
            continue
        t0 = time.time()
        man[s] = download_series(client, s, since, args.out_dir)
        man_p.write_text(json.dumps(man, indent=1))
        log.info("DONE %s: %d markets, %d candles in %.0fs", s, man[s]["n_markets"],
                 man[s]["n_candles"], time.time() - t0)

    rows = load_rows({s: man[s] for s in args.series if s in man})
    settled = ornn_settled(rows)
    write_csv(args.out_dir / "ornn_settled.csv", SETTLED_COLUMNS, settled)
    print(f"{len(rows)} markets; {len(settled)} (index, kind, date) groups -> {args.out_dir / 'ornn_settled.csv'}")
    print("Index names / sources seen:")
    for k in sorted({(r["series"], r["index_name"], r["settlement_source"], r["source_url"]) for r in rows}):
        print("  ", " | ".join(k))
    bad = [r for r in settled if r["consistent"] is False]
    print(f"{len(bad)} groups where the value contradicts a result; "
          f"{sum(r['n_distinct_values'] > 1 for r in settled)} with >1 distinct value; "
          f"{sum(r['n_scalar'] for r in settled)} scalar (early-closed) markets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
