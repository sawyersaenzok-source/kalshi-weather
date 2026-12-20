"""Record quotes and order books for every Kalshi market that settles on Zillow data.

READ-ONLY. Uses Kalshi's public market-data endpoints only; never order endpoints.

Purpose: see exactly when prices move around Zillow's monthly update. On 2026-12-12
several markets repriced days before the files on Zillow's research page changed.

Meant to run every 15 minutes (scripts/install_zillow_logger_task.ps1). Each run
writes data/live/zillow/YYYY-MM-DD/YYYYMMDDTHHMMSSZ.json.gz (UTC) with, per open
market, the fields in MARKET_FIELDS and the full order book (bids only, as Kalshi
lists them: a NO bid at p is a YES ask at 1 - p). data/live is backed up hourly.

Once per UTC day it finds the series whose settlement sources name Zillow, checks
which have open markets, and saves full rules and strikes to static/YYYY-MM-DD.json.gz.
Runs in between ask only those series, but list each one's markets afresh, so new
strikes are caught at the next run. A series that had nothing open is picked up the
next day. One line per run goes to data/live/zillow/runs.csv; check it for gaps.

    python -m kalshi_weather.zillow_logger
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import sys
from pathlib import Path

from kalshi_weather.history import KalshiClient
from kalshi_weather.live_logger import fetch_orderbooks, iso, utcnow

MARKET_FIELDS = ["ticker", "event_ticker", "status", "open_time", "close_time", "yes_bid_dollars",
                 "yes_ask_dollars", "yes_bid_size_fp", "yes_ask_size_fp", "last_price_dollars",
                 "volume_fp", "open_interest_fp"]
RUNS_COLUMNS = ["run_started_utc", "run_finished_utc", "snapshot", "series", "markets",
                "orderbooks", "new_tickers", "errors"]

log = logging.getLogger("kalshi_weather.zillow_logger")


def is_zillow(series: dict) -> bool:
    return any("zillow" in f"{s.get('name', '')} {s.get('url', '')}".lower()
               for s in series.get("settlement_sources") or [])


def open_markets(client: KalshiClient, series: str) -> list[dict]:
    return list(client.paginate("/markets", {"series_ticker": series, "status": "open", "limit": 1000}))


def _dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(obj, f)


def daily_static(client: KalshiClient, out: Path, day: str) -> dict[str, list[dict]]:
    """{series: full open markets} for today's Zillow series, saved once per day."""
    listed = client.get("/series", {"category": "Economics"}).get("series", [])
    markets = {s["ticker"]: open_markets(client, s["ticker"]) for s in listed if is_zillow(s)}
    if not markets:
        raise RuntimeError("no Zillow series found")
    _dump(out / "static" / f"{day}.json.gz", {"fetched_at_utc": iso(utcnow()), "series": markets})
    return markets


def run(out: Path, client: KalshiClient | None = None) -> dict:
    client = client or KalshiClient()
    started = utcnow()
    day = started.strftime("%Y-%m-%d")
    static = out / "static" / f"{day}.json.gz"
    state_path = out / "known_tickers.json"
    known = set(json.loads(state_path.read_text())) if state_path.exists() else set()
    errors, markets = [], []
    if static.exists():
        with gzip.open(static, "rt", encoding="utf-8") as f:
            series = [s for s, ms in json.load(f)["series"].items() if ms]
        for s in series:
            try:
                markets += open_markets(client, s)
            except Exception as e:  # noqa: BLE001 - recorded, run continues
                errors.append(f"{s}: {e}")
    else:
        full = daily_static(client, out, day)
        series = [s for s, ms in full.items() if ms]
        markets = [m for ms in full.values() for m in ms]
    fetched = iso(utcnow())
    tickers = [m["ticker"] for m in markets]
    books = {}
    for i in range(0, len(tickers), 50):
        try:
            books.update(fetch_orderbooks(client, tickers[i:i + 50]))
        except Exception as e:  # noqa: BLE001
            errors.append(f"books {i}: {e}")
    new = sorted(set(tickers) - known)
    finished = utcnow()
    path = out / day / (started.strftime("%Y%m%dT%H%M%SZ") + ".json.gz")
    _dump(path, {"run_started_utc": iso(started), "markets_fetched_utc": fetched,
                 "run_finished_utc": iso(finished), "read_only": True, "new_tickers": new,
                 "markets": [{k: m.get(k) for k in MARKET_FIELDS} for m in markets],
                 "orderbooks": books, "errors": errors})
    state_path.write_text(json.dumps(sorted(known | set(tickers))))
    summary = {"run_started_utc": iso(started), "run_finished_utc": iso(finished),
               "snapshot": path.relative_to(out).as_posix(), "series": len(series),
               "markets": len(markets), "orderbooks": len(books), "new_tickers": len(new),
               "errors": " | ".join(errors)}
    runs = out / "runs.csv"
    header = not runs.exists()
    with runs.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RUNS_COLUMNS)
        if header:
            w.writeheader()
        w.writerow(summary)
    return summary


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out-dir", type=Path, default=Path("data/live/zillow"))
    p.add_argument("--log-file", type=Path, default=Path("logs/zillow_logger.log"))
    args = p.parse_args(argv)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(args.log_file, encoding="utf-8")]
    if sys.stderr is not None:          # None under pythonw.exe
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    try:
        s = run(args.out_dir)
    except Exception:
        log.exception("run failed")
        return 1
    log.info("snapshot %s", s)
    return 0 if s["markets"] else 1


if __name__ == "__main__":
    sys.exit(main())
