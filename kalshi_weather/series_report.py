"""One row per Kalshi series from the series_scan census, with sampled spreads.

Writes data/series_scan/series_summary.csv (every series, all categories).

Spread columns (both YES ask minus YES bid, two-sided quotes only):
  spread_open    median over the series' open markets at one moment (the scan)
  spread_hist    median daily-close spread over up to 5 of its most-traded settled
                 markets. Busy markets have tighter quotes, so this flatters a series.

    python -m kalshi_weather.series_report
"""

from __future__ import annotations

import csv
import json
import logging
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

from kalshi_weather.history import KalshiClient, parse_ts
from kalshi_weather.scout_candidates import flag
from kalshi_weather.series_scan import DAY, OUT, load_aggs

log = logging.getLogger("kalshi_weather.series_report")
SAMPLE = 5
BATCH = 100
COLUMNS = ["series", "title", "category", "frequency", "flag", "flag_reason", "settlement_sources", "active_6m",
           "settled_markets", "traded_markets", "settled_events", "settlement_days",
           "median_days_between_settlements", "total_volume", "median_daily_volume",
           "mean_event_volume", "spread_open", "open_markets", "open_two_sided",
           "spread_hist", "spread_hist_quotes", "lifetime_volume", "sample_ticker", "sample_rules"]


def two_sided_spread(bid, ask) -> float | None:
    if bid in (None, "") or ask in (None, ""):
        return None
    b, a = float(bid), float(ask)
    return round(a - b, 4) if b > 0 and a < 1 else None


def candle_spread(c: dict) -> float | None:
    def close(side):
        d = c.get(side) or {}
        return d.get("close_dollars", d.get("close"))
    return two_sided_spread(close("yes_bid"), close("yes_ask"))


def median_gap(days: set[int]) -> float | None:
    d = sorted(days)
    return statistics.median(b - a for a, b in zip(d, d[1:])) if len(d) > 1 else None


def sample_spreads(aggs: dict, cut: float, path: Path) -> dict[str, list[float]]:
    if path.exists():
        return json.loads(path.read_text())
    client = KalshiClient(min_interval=0.4)
    owner, live, hist = {}, [], []
    for s, a in aggs.items():
        for vol, t, o, c in a["recent"][:SAMPLE]:
            if vol <= 0 or not o or not c:
                continue
            owner[t] = s
            (live if parse_ts(c).timestamp() >= cut else hist).append((t, o, c))
    out: dict[str, list[float]] = {}

    def add(ticker, candles):
        out.setdefault(owner[ticker], []).extend(
            x for x in (candle_spread(c) for c in candles) if x is not None)

    now = int(datetime.now(timezone.utc).timestamp())
    for i in range(0, len(live), BATCH):
        chunk = [t for t, _, _ in live[i:i + BATCH]]
        d = client.get("/markets/candlesticks", {"market_tickers": ",".join(chunk), "period_interval": 1440,
                                                 "start_ts": int(cut) - 30 * DAY, "end_ts": now})
        for m in d.get("markets", []):
            add(m["market_ticker"], m.get("candlesticks", []))
    log.info("live spreads done: %d markets", len(live))
    # Only series with nothing from the live window need the one-by-one historical calls.
    todo = [x for x in hist if not out.get(owner[x[0]])]
    per: dict[str, int] = {}
    for t, o, c in todo:
        s = owner[t]
        per[s] = per.get(s, 0) + 1
        if per[s] > 2:
            continue
        try:
            d = client.get(f"/historical/markets/{t}/candlesticks", {
                "start_ts": int(parse_ts(o).timestamp()) - DAY, "end_ts": int(parse_ts(c).timestamp()) + DAY,
                "period_interval": 1440})
        except requests.HTTPError:
            continue
        add(t, d.get("candlesticks", []))
    path.write_text(json.dumps(out))
    log.info("historical spreads done: %d series", len(per))
    return out


def build(out: Path = OUT) -> list[dict]:
    meta = json.loads((out / "meta.json").read_text())
    cut = parse_ts(meta["cutoff"]).timestamp()
    series = {s["ticker"]: s for s in json.loads((out / "series.json").read_text())}
    quotes = json.loads((out / "open_quotes.json").read_text())["series"]
    aggs = load_aggs(out)
    spreads = sample_spreads(aggs, cut, out / "spread_samples.json")
    rows = []
    for t in sorted(set(series) | set(aggs)):
        s, a = series.get(t, {}), aggs.get(t)
        q = quotes.get(t, [])
        sp = [x for x in (two_sided_spread(m[1], m[2]) for m in q) if x is not None]
        h = spreads.get(t, [])
        r = {"series": t, "title": s.get("title", "(not in /series)"), "category": s.get("category", ""),
             "frequency": s.get("frequency", ""), **dict(zip(("flag", "flag_reason"), flag(t))),
             "settlement_sources": "; ".join(x.get("name") or x.get("url") or "(unnamed)" for x in s.get("settlement_sources") or []),
             "active_6m": int(a is not None), "open_markets": len(q), "open_two_sided": len(sp),
             "spread_open": round(statistics.median(sp), 4) if sp else "",
             "spread_hist": round(statistics.median(h), 4) if h else "", "spread_hist_quotes": len(h),
             "lifetime_volume": round(float(s.get("volume_fp") or 0)),
             "settled_markets": 0, "traded_markets": 0, "settled_events": 0, "settlement_days": 0,
             "total_volume": 0, "median_daily_volume": ""}
        if a:
            gap = median_gap(a["settle_days"])
            r.update(settled_markets=a["markets"], traded_markets=a["traded"], settled_events=len(a["events"]),
                     settlement_days=len(a["settle_days"]), total_volume=round(a["volume"]),
                     median_days_between_settlements="" if gap is None else gap,
                     median_daily_volume=round(statistics.median(a["days"].values())) if a["days"] else 0,
                     mean_event_volume=round(a["volume"] / len(a["events"])),
                     sample_ticker=a["sample"]["ticker"], sample_rules=a["sample"]["rules_primary"])
        rows.append(r)
    with (out / "series_summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return rows


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    rows = build()
    act = [r for r in rows if r["active_6m"]]
    print(f"{len(rows)} series, {len(act)} with settled markets in the window, "
          f"{sum(r['settled_markets'] for r in act):,} settled markets")
    cats: dict[str, list] = {}
    for r in act:
        cats.setdefault(r["category"], []).append(r)
    for c, rs in sorted(cats.items(), key=lambda kv: -len(kv[1])):
        sp = [r["spread_open"] for r in rs if r["spread_open"] != ""]
        print(f"  {c:25} {len(rs):5} series {sum(r['settled_markets'] for r in rs):9,} markets  "
              f"median daily vol {statistics.median(r['median_daily_volume'] for r in rs):>8,.0f}  "
              f"median spread {100 * statistics.median(sp) if sp else float('nan'):.1f}c")
    return 0


if __name__ == "__main__":
    sys.exit(main())
