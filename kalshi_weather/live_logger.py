"""Take one live snapshot of Kalshi daily-high order books plus the latest NBM forecast.

READ-ONLY. Uses Kalshi's public market-data endpoints (GET /markets,
GET /markets/orderbooks) and the IEM MOS archive. Never calls order endpoints.

Each run (meant to be scheduled every 15 minutes) writes one gzipped JSON file:

    data/live/YYYY-MM-DD/YYYYMMDDTHHMMSSZ.json.gz   (UTC date and time)

holding, per series:
- every open market exactly as Kalshi returned it (prices, sizes, volume,
  rules_primary), with the UTC time it was fetched;
- the full order book of each market as returned (all price levels). Kalshi
  lists only bids: `yes_dollars` are YES bids and `no_dollars` are NO bids, as
  [price, size] pairs. A NO bid at p is a YES ask at 1 - p, so the two lists
  together are the whole book;
- the station named in each market's rules and the ICAO id we forecast for.

and, per station, the rows of the latest NBM (NBS) run IEM has. IEM is asked
at most once per --forecast-every minutes per station; between fetches the
cached run is copied in and marked "cached".

One line per run is appended to data/live/runs.csv, so gaps (laptop asleep,
network down) and errors are easy to spot. A failure in one series or station
is recorded and the rest of the run carries on.

    python -m kalshi_weather.live_logger
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kalshi_weather.forecasts import IEMClient, parse_mos_csv
from kalshi_weather.history import KalshiClient, settlement_source, station

# Series to log, with the ICAO station we expect from their rules. The rules
# win when they name a CLI code (CLINYC -> KNYC); the expected value is the
# fallback and a mismatch is logged as a warning.
SERIES = {"KXHIGHNY": "KNYC", "KXHIGHCHI": "KMDW", "KXHIGHDEN": "KDEN"}

NBM_MODEL = "NBS"
BOOK_BATCH = 50          # tickers per GET /markets/orderbooks request
RUNS_COLUMNS = [
    "run_started_utc", "run_finished_utc", "snapshot", "series_ok", "markets",
    "orderbooks", "forecasts_fetched", "forecasts_cached", "errors",
]

log = logging.getLogger("kalshi_weather.live_logger")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def icao_from_rules(rules: str) -> str | None:
    """'Chicago (CLIMDW)' in the rules -> 'KMDW'. None if no CLI code is named."""
    m = re.search(r"\bCLI([A-Z]{3})\b", station(rules))
    return "K" + m.group(1) if m else None


# ----------------------------------------------------------------- Kalshi

def fetch_series(client: KalshiClient, series: str, expected_icao: str) -> dict:
    fetched = utcnow()
    markets = list(client.paginate("/markets", {"series_ticker": series, "status": "open",
                                                "limit": 1000}))
    stations = {}
    for m in markets:
        rules = m.get("rules_primary", "")
        icao = icao_from_rules(rules)
        if icao is None:
            log.warning("%s: no CLI code in rules station %r; using %s",
                        m.get("ticker"), station(rules), expected_icao)
            icao = expected_icao
        elif icao != expected_icao:
            log.warning("%s: rules name %s, expected %s; following the rules",
                        m.get("ticker"), icao, expected_icao)
        stations[m["ticker"]] = {"rules_station": station(rules),
                                 "settlement_source": settlement_source(rules),
                                 "icao": icao}
    return {"fetched_at_utc": iso(fetched), "markets": markets, "stations": stations}


def fetch_orderbooks(client: KalshiClient, tickers: list[str]) -> dict:
    books = {}
    for i in range(0, len(tickers), BOOK_BATCH):
        chunk = tickers[i:i + BOOK_BATCH]
        fetched = iso(utcnow())
        data = client.get("/markets/orderbooks", [("tickers", t) for t in chunk])
        for ob in data.get("orderbooks", []):
            books[ob["ticker"]] = {"fetched_at_utc": fetched,
                                   "orderbook_fp": ob.get("orderbook_fp")}
    missing = [t for t in tickers if t not in books]
    if missing:
        raise RuntimeError(f"no order book returned for {missing}")
    return books


# --------------------------------------------------------------- forecast

def latest_run(rows: list[dict]) -> tuple[str, list[dict]]:
    runtime = max(r["runtime"] for r in rows)
    return runtime, [r for r in rows if r["runtime"] == runtime]


def get_forecast(iem: IEMClient, icao: str, cache_dir: Path, now: datetime,
                 refresh: timedelta) -> dict:
    """Latest NBM run for a station: from IEM if the cache is stale, else the cache.

    On a fetch error the cached run (if any) is returned with the error noted.
    """
    path = cache_dir / f"latest_{icao}.json"
    cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if cached and now - datetime.fromisoformat(cached["fetched_at_utc"].replace("Z", "+00:00")) < refresh:
        return {**cached, "status": "cached"}
    try:
        text = iem.mos_csv(NBM_MODEL, now - timedelta(hours=30), now, retries=2, station=icao)
        rows = parse_mos_csv(text)
        if not rows:
            raise RuntimeError(f"IEM returned no {NBM_MODEL} rows for {icao}")
        runtime, run_rows = latest_run(rows)
        fresh = {"station": icao, "model": NBM_MODEL, "fetched_at_utc": iso(now),
                 "runtime_utc": runtime.replace(" ", "T") + "Z", "rows": run_rows}
        cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(fresh), encoding="utf-8")
        return {**fresh, "status": "fetched"}
    except Exception as e:  # noqa: BLE001 - recorded, run continues
        log.warning("NBM fetch for %s failed: %s", icao, e)
        if cached:
            return {**cached, "status": "cached_after_error", "error": str(e)}
        return {"station": icao, "model": NBM_MODEL, "status": "error", "error": str(e)}


# -------------------------------------------------------------------- run

def run(out_dir: Path, kalshi: KalshiClient | None = None, iem: IEMClient | None = None,
        series: dict[str, str] | None = None,
        forecast_every: timedelta = timedelta(minutes=55)) -> dict:
    kalshi = kalshi or KalshiClient()
    iem = iem or IEMClient(min_interval=12.0)
    series = series or SERIES
    started = utcnow()
    snap = {"run_started_utc": iso(started), "read_only": True,
            "series": {}, "forecasts": {}, "errors": []}

    icaos = []
    for s, expected in series.items():
        try:
            entry = fetch_series(kalshi, s, expected)
            tickers = [m["ticker"] for m in entry["markets"]]
            entry["orderbooks"] = fetch_orderbooks(kalshi, tickers) if tickers else {}
            snap["series"][s] = entry
            icaos += [v["icao"] for v in entry["stations"].values()] or [expected]
        except Exception as e:  # noqa: BLE001 - recorded, run continues
            log.error("%s failed: %s", s, e)
            snap["errors"].append(f"{s}: {e}")
            icaos.append(expected)

    for icao in dict.fromkeys(icaos):
        fc = get_forecast(iem, icao, out_dir / "nbm", utcnow(), forecast_every)
        snap["forecasts"][icao] = fc
        if "error" in fc:
            snap["errors"].append(f"NBM {icao}: {fc['error']}")

    finished = utcnow()
    snap["run_finished_utc"] = iso(finished)
    path = out_dir / started.strftime("%Y-%m-%d") / (started.strftime("%Y%m%dT%H%M%SZ") + ".json.gz")
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(snap, f)

    summary = {
        "run_started_utc": snap["run_started_utc"], "run_finished_utc": snap["run_finished_utc"],
        "snapshot": path.relative_to(out_dir).as_posix(),
        "series_ok": len(snap["series"]),
        "markets": sum(len(e["markets"]) for e in snap["series"].values()),
        "orderbooks": sum(len(e["orderbooks"]) for e in snap["series"].values()),
        "forecasts_fetched": sum(f["status"] == "fetched" for f in snap["forecasts"].values()),
        "forecasts_cached": sum(f["status"].startswith("cached") for f in snap["forecasts"].values()),
        "errors": " | ".join(snap["errors"]),
    }
    runs = out_dir / "runs.csv"
    new = not runs.exists()
    with runs.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RUNS_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(summary)
    return {"path": path, "summary": summary, "snapshot": snap}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out-dir", type=Path, default=Path("data/live"))
    p.add_argument("--log-file", type=Path, default=Path("logs/live_logger.log"))
    p.add_argument("--forecast-every", type=int, default=55,
                   help="minutes between IEM requests per station (default 55)")
    args = p.parse_args(argv)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(args.log_file, encoding="utf-8")]
    if sys.stderr is not None:          # None under pythonw.exe (scheduled, no console)
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=handlers)
    try:
        res = run(args.out_dir, forecast_every=timedelta(minutes=args.forecast_every))
    except Exception:
        log.exception("run failed")
        return 1
    log.info("snapshot %s", res["summary"])
    # Non-zero only when nothing at all was captured, so Task Scheduler shows it.
    return 0 if res["summary"]["series_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
