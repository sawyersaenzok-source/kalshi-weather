"""Download settled Kalshi earnings-call mention markets, their hourly candles and call times.

Read-only: public market-data endpoints only (history.py's client; live and
historical merged by ticker). Never touches order endpoints. No transcripts.

Series: every series tagged "Earnings mentions" or whose ticker matches
KXEARNINGSMENTION* / KXMENTIONEARN* (plus the misspelt KXEARNIGNSMENTIONJPM and
Berkshire's KXBRKEM / KXBRKMENTION). One event = one company's call; one
market = one word or phrase, from `custom_strike.Word` (the ticker suffix is
not reliable: KXEARNINGSMENTIONMETA-26OCT21-WOND is "Muse (3+ times)").

Call time: Kalshi's milestone for the event (GET /milestones, type
company_report): `start_date` is the scheduled call start. Market close_time is
not the call time (META 26OCT21 markets all closed the next morning).

Outputs, in data/earnings/:
  series.json                 the series list used
  milestones.json             all company_report milestones
  markets/<series>.json.gz    settled markets (raw API fields) + compact candles
                              [end_ts, yes_bid_close, yes_ask_close, price_close, volume]
  manifest.json               resumable

    python -m kalshi_weather.earnings_history
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

from kalshi_weather.gpu_history import fetch_candles_chunked
from kalshi_weather.history import KalshiClient, fetch_settled_markets, parse_ts
from kalshi_weather.scout_calibration import fetch_batched

log = logging.getLogger("kalshi_weather.earnings_history")
OUT = Path("data/earnings")
SERIES_RE = re.compile(r"^KX(?:EARNINGSMENTION|EARNIGNSMENTION|MENTIONEARN|BRKEM$|BRKMENTION$)")
TAG = "Earnings mentions"


def is_earnings_series(s: dict) -> bool:
    return bool(SERIES_RE.match(s.get("ticker", ""))) or TAG in (s.get("tags") or [])


def compact(c: dict) -> list:
    def close(side):
        d = c.get(side) or {}
        return d.get("close_dollars", d.get("close"))
    return [int(c["end_period_ts"]), close("yes_bid"), close("yes_ask"), close("price"),
            c.get("volume_fp", c.get("volume"))]


def download_series(client: KalshiClient, series: str, since: datetime, cutoff: float, out: Path) -> dict:
    markets = fetch_settled_markets(client, series, since)
    live = [m for m, ep in markets if ep == "live" and parse_ts(m["settlement_ts"]).timestamp() >= cutoff]
    batched = fetch_batched(client, live) if live else {}
    rows = []
    for m, ep in markets:
        cs = batched.get(m["ticker"]) or fetch_candles_chunked(client, series, m, ep)
        if not cs:
            log.warning("%s: no candles", m["ticker"])
        rows.append({**m, "endpoint": ep, "candles": [compact(c) for c in cs]})
    with gzip.open(out / f"{series}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(rows, f)
    return {"n_markets": len(rows), "n_events": len({m["event_ticker"] for m in rows}),
            "n_candles": sum(len(r["candles"]) for r in rows)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", type=date.fromisoformat, default=date(2024, 1, 1))
    ap.add_argument("--out-dir", type=Path, default=OUT)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    out = args.out_dir
    (out / "markets").mkdir(parents=True, exist_ok=True)
    client = KalshiClient(min_interval=0.25)

    series = [s for s in client.get("/series", {"include_volume": "true"})["series"] if is_earnings_series(s)]
    (out / "series.json").write_text(json.dumps(series, indent=1))
    log.info("%d earnings-mention series", len(series))
    ms = list(client.paginate("/milestones", {"limit": 500, "type": "company_report"}, key="milestones"))
    (out / "milestones.json").write_text(json.dumps(ms, indent=1))
    log.info("%d company_report milestones", len(ms))

    cutoff = parse_ts(client.get("/historical/cutoff")["market_settled_ts"]).timestamp()
    since = datetime(args.since.year, args.since.month, args.since.day, tzinfo=timezone.utc)
    man_p = out / "manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {}
    for i, s in enumerate(sorted(x["ticker"] for x in series), 1):
        if s in man:
            continue
        t0 = time.time()
        man[s] = download_series(client, s, since, cutoff, out / "markets")
        man_p.write_text(json.dumps(man, indent=1))
        log.info("[%d/%d] %s: %d markets, %d events, %d candles in %.0fs", i, len(series), s,
                 man[s]["n_markets"], man[s]["n_events"], man[s]["n_candles"], time.time() - t0)
    print(f"{len(man)} series, {sum(v['n_markets'] for v in man.values())} markets, "
          f"{sum(v['n_events'] for v in man.values())} events -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
