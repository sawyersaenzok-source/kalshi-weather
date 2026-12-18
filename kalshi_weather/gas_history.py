"""Download settled Kalshi AAA national gas-price markets and save each day's AAA value.

Read-only: reuses history.py (public market-data endpoints, live + historical
merged by ticker). Never touches order endpoints.

Series (national average, regular gas, per AAA):
  KXAAAGASD  daily    "above $X" ladder, settles on AAA's print for date D
  KXAAAGASW  weekly   same, settles on the Monday print
  KXAAAGASM  monthly  same, settles on the month-end print

Every contract is "strictly greater than $X on <date> according to AAA" (read
from rules_primary; the threshold comes from floor_strike and is checked
against yes_sub_title). Outputs, in data/gas/:
  <series>_<from>_<to>_markets.csv / _candles_1h.csv   (one pair per series)
  manifest.json                                         (resumable)
  aaa_daily.csv     one row per settled date: AAA value from Kalshi's
                    expiration_value, plus the bounds implied by the results

    python -m kalshi_weather.gas_history --days 365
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
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kalshi_weather.history import KalshiClient, market_date, run, settlement_source

SERIES = ["KXAAAGASD", "KXAAAGASW", "KXAAAGASM"]

log = logging.getLogger("kalshi_weather.gas_history")

GAS_MARKET_COLUMNS = [
    "series", "ticker", "event_ticker", "market_date", "strike_type", "floor_strike",
    "cap_strike", "threshold", "yes_sub_title", "result", "expiration_value",
    "settlement_value_dollars", "open_time", "close_time", "settlement_ts", "volume_fp",
    "open_interest_fp", "last_price_dollars", "region", "settlement_source",
    "rules_primary", "rules_secondary", "endpoint",
]

AAA_DAILY_COLUMNS = ["date", "aaa_value", "value_series", "n_distinct_values",
                     "yes_lower_bound", "no_upper_bound", "consistent", "series_seen"]

_REGION_RE = re.compile(r"gas prices for (?:the )?(.+?) (?:are|is) strictly", re.I)
_RULE_KIND_RE = re.compile(r"strictly greater than \$", re.I)


def region(rules: str) -> str:
    m = _REGION_RE.search(" ".join((rules or "").split()))  # some rules contain a stray newline
    return m.group(1).strip() if m else ""


def gas_source(rules: str) -> str:
    """Some monthly rules read 'according to AAA,  the market resolves' (no 'then')."""
    m = re.search(r"according to ([^,]+),", rules or "")
    return m.group(1).strip() if m else settlement_source(rules)


def gas_date(rules: str, event_ticker: str) -> str:
    """Settlement date as written in the rules; falls back to the event ticker.

    The ticker alone isn't enough: one event is named KXAAAGASW-26MAR16TH.
    """
    m = re.search(r"\bon ([A-Z][a-z]{2}) (\d{1,2}), (\d{4})\b", rules or "")
    from_rules = datetime.strptime(" ".join(m.groups()), "%b %d %Y").date() if m else None
    from_ticker = market_date(event_ticker)
    if from_rules and from_ticker and from_rules != from_ticker:
        log.warning("%s: rules say %s, ticker says %s; using the rules",
                    event_ticker, from_rules, from_ticker)
    d = from_rules or from_ticker
    return d.isoformat() if d else ""


def _dec(v) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def threshold(m: dict) -> Decimal | None:
    """Dollar threshold for an 'above $X' contract, or None if it isn't one.

    Requires strike_type 'greater' and the rules' 'strictly greater than $',
    then checks the number in yes_sub_title so a convention change is caught.
    """
    if m.get("strike_type") != "greater":
        return None
    if not _RULE_KIND_RE.search(m.get("rules_primary") or ""):
        log.warning("%s: rules don't say 'strictly greater than $': %r",
                    m.get("ticker"), (m.get("rules_primary") or "")[:120])
        return None
    thr = _dec(m.get("floor_strike"))
    nums = [Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", m.get("yes_sub_title") or "")]
    if thr is None or nums != [thr]:
        log.warning("%s: yes_sub_title %r disagrees with floor_strike %s",
                    m.get("ticker"), m.get("yes_sub_title"), m.get("floor_strike"))
    return thr


def gas_market_row(m: dict, endpoint: str) -> dict:
    rules = m.get("rules_primary", "")
    thr = threshold(m)
    row = {c: m.get(c, "") for c in GAS_MARKET_COLUMNS}
    row.update(
        series=m["event_ticker"].split("-")[0],
        market_date=gas_date(rules, m["event_ticker"]),
        threshold="" if thr is None else str(thr),
        region=region(rules),
        settlement_source=gas_source(rules),
        endpoint=endpoint,
    )
    return {k: ("" if v is None else v) for k, v in row.items()}


def aaa_daily(market_rows: list[dict]) -> list[dict]:
    """One row per settled date. aaa_value is Kalshi's expiration_value.

    Cross-check: for 'strictly greater than' contracts, every YES threshold must
    be below the value and every NO threshold at or above it.
    """
    by_date: dict[str, list[dict]] = defaultdict(list)
    for r in market_rows:
        if r["result"] in ("yes", "no") and r["market_date"] and r["region"] == "United States":
            by_date[r["market_date"]].append(r)
    out = []
    for d in sorted(by_date):
        rows = by_date[d]
        vals: dict[Decimal, set] = defaultdict(set)
        for r in rows:
            v = _dec(r["expiration_value"])
            if v is not None:
                vals[v].add(r["series"])
        yes_thr = [Decimal(r["threshold"]) for r in rows if r["threshold"] and r["result"] == "yes"]
        no_thr = [Decimal(r["threshold"]) for r in rows if r["threshold"] and r["result"] == "no"]
        lo = max(yes_thr) if yes_thr else None
        hi = min(no_thr) if no_thr else None
        value, src = None, ""
        if vals:
            # Most-reported value; ties -> prefer daily, then weekly, then monthly.
            rank = {s: i for i, s in enumerate(SERIES)}
            value, srcs = max(vals.items(), key=lambda kv: (len(kv[1]), -min(rank.get(s, 9) for s in kv[1])))
            src = "+".join(sorted(srcs, key=lambda s: rank.get(s, 9)))
        ok = ""
        if value is not None:
            ok = (lo is None or value > lo) and (hi is None or value <= hi)
        out.append({
            "date": d, "aaa_value": "" if value is None else str(value), "value_series": src,
            "n_distinct_values": len(vals),
            "yes_lower_bound": "" if lo is None else str(lo),
            "no_upper_bound": "" if hi is None else str(hi),
            "consistent": ok,
            "series_seen": "+".join(sorted({r["series"] for r in rows})),
        })
    return out


def load_market_rows(paths) -> list[dict]:
    rows = []
    for p in paths:
        with Path(p).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                # Re-derive, so parser fixes apply to files already downloaded.
                rules = r["rules_primary"]
                r.update(region=region(rules), settlement_source=gas_source(rules),
                         market_date=gas_date(rules, r["event_ticker"]))
                rows.append(r)
    return rows


def write_rows(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--out-dir", type=Path, default=Path("data/gas"))
    ap.add_argument("--series", nargs="*", default=SERIES)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    man_p = args.out_dir / "manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {}
    client = KalshiClient(min_interval=0.25)
    for s in args.series:
        if s in man:
            log.info("%s already downloaded (%s); skipping", s, man[s]["markets_csv"])
            continue
        t0 = time.time()
        res = run(args.days, args.out_dir, s, client, row_fn=gas_market_row, columns=GAS_MARKET_COLUMNS)
        man[s] = {"markets_csv": str(res["markets_csv"]), "candles_csv": str(res["candles_csv"]),
                  "n_markets": res["n_markets"], "n_candles": res["n_candles"]}
        man_p.write_text(json.dumps(man, indent=1))
        log.info("DONE %s: %d markets, %d candles in %.0fs", s, res["n_markets"],
                 res["n_candles"], time.time() - t0)

    rows = load_market_rows(man[s]["markets_csv"] for s in args.series if s in man)
    srcs = sorted({(r["series"], r["settlement_source"], r["region"]) for r in rows})
    print("Series / settlement source / region seen:")
    for s, src, reg in srcs:
        print(f"  {s}: {src or '(unparsed)'} | {reg or '(unparsed)'}")
    daily = aaa_daily(rows)
    write_rows(args.out_dir / "aaa_daily.csv", AAA_DAILY_COLUMNS, daily)
    n_val = sum(1 for r in daily if r["aaa_value"])
    bad = [r for r in daily if r["consistent"] is False]
    multi = [r for r in daily if r["n_distinct_values"] > 1]
    print(f"\n{len(daily)} settled dates, {n_val} with an AAA value -> {args.out_dir / 'aaa_daily.csv'}")
    print(f"  {len(bad)} dates where the value contradicts a result; {len(multi)} with >1 distinct value")
    return 0


if __name__ == "__main__":
    sys.exit(main())
