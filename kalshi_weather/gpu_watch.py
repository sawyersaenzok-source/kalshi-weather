"""Daily check: have Kalshi's Ornn-settled markets (GPU compute, DDR5, tokens) reopened?

READ-ONLY. Uses Kalshi's public market-data endpoints only; never order endpoints,
and never Ornn itself (its terms forbid automated access).

Each run:
  1. GET /series, and keep every series whose settlement sources name Ornn. The 49
     known on 2026-12-20 are in KNOWN; any other is reported as new.
  2. For each, list markets with status "open" and "unopened" (scheduled).
  3. Append one line to data/live/gpu_watch/runs.csv.
  4. If anything is open or scheduled, or a new series appears, save the full
     market and series records to data/live/gpu_watch/YYYY-MM-DD.json.gz and write
     data/live/gpu_watch/ALERT.txt (overwritten each time, never deleted here).

Meant to run once a day (scripts/install_gpu_watch_task.ps1). data/live is
backed up hourly. The laptop can sleep, so check runs.csv for missed days.

    python -m kalshi_weather.gpu_watch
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
from kalshi_weather.live_logger import iso, utcnow

OUT = Path("data/live/gpu_watch")
RUNS_COLUMNS = ["run_started_utc", "run_finished_utc", "ornn_series", "new_series", "series_with_markets",
                "open_markets", "unopened_markets", "errors"]
KNOWN = frozenset("""
KXA100MAX KXA100MON KXA100MS KXA100Q KXA100W KXA100WS KXANTHTOKEND KXANTHTOKENM KXB100MS KXB200AVGTEST
KXB200MAX KXB200MON KXB200MS KXB200Q KXB200TEST KXB200W KXB200WS KXDDR5EMS KXDDR5EWS KXDDR5MS KXDDR5WS
KXDEEPTOKEND KXDEEPTOKENM KXGOOGTOKEND KXGOOGTOKENM KXH100MAX KXH100MON KXH100MS KXH100Q KXH100W
KXH100WS KXH200MAX KXH200MON KXH200MS KXH200Q KXH200W KXH200WS KXOPENTOKEND KXOPENTOKENM KXRTX5090MAX
KXRTX5090MON KXRTX5090MS KXRTX5090Q KXRTX5090W KXRTX5090WS KXRTXPRO6000MON KXRTXPRO6000W KXTESTB200
KXTESTINGGG
""".split())

log = logging.getLogger("kalshi_weather.gpu_watch")


def is_ornn(series: dict) -> bool:
    return any("ornn" in f"{s.get('name', '')} {s.get('url', '')}".lower()
               for s in series.get("settlement_sources") or [])


def check(client: KalshiClient) -> dict:
    """Return the run summary plus the records worth saving."""
    series = [s for s in client.get("/series")["series"] if is_ornn(s)]
    found, errors = {}, []
    for s in sorted(series, key=lambda x: x["ticker"]):
        for status in ("open", "unopened"):
            try:
                ms = list(client.paginate("/markets", {"series_ticker": s["ticker"], "status": status,
                                                       "limit": 1000}))
            except Exception as e:  # noqa: BLE001 - one bad series shouldn't stop the check
                errors.append(f"{s['ticker']} {status}: {e}")
                continue
            if ms:
                found.setdefault(s["ticker"], {})[status] = ms
    new = sorted({s["ticker"] for s in series} - KNOWN)
    return {
        "series": series, "found": found, "new": new, "errors": errors,
        "n_open": sum(len(v.get("open", [])) for v in found.values()),
        "n_unopened": sum(len(v.get("unopened", [])) for v in found.values()),
    }


def alert_text(res: dict, when: str) -> str:
    lines = [f"Ornn-settled Kalshi markets found at {when} (UTC). Read-only check; nothing was traded.", ""]
    for t, v in sorted(res["found"].items()):
        lines.append(f"{t}: {len(v.get('open', []))} open, {len(v.get('unopened', []))} scheduled")
    if res["new"]:
        lines.append("")
        lines.append("New Ornn series not seen on 2026-12-20: " + ", ".join(res["new"]))
    return "\n".join(lines) + "\n"


def run(client: KalshiClient, out: Path = OUT) -> dict:
    started = utcnow()
    res = check(client)
    finished = utcnow()
    out.mkdir(parents=True, exist_ok=True)
    if res["found"] or res["new"]:
        with gzip.open(out / f"{started:%Y-%m-%d}.json.gz", "wt", encoding="utf-8") as f:
            json.dump({"run_started_utc": iso(started), "found": res["found"], "new": res["new"],
                       "series": [s for s in res["series"] if s["ticker"] in res["found"] or
                                  s["ticker"] in res["new"]]}, f)
        (out / "ALERT.txt").write_text(alert_text(res, iso(started)), encoding="utf-8")
    runs = out / "runs.csv"
    first = not runs.exists()
    with runs.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=RUNS_COLUMNS)
        if first:
            w.writeheader()
        w.writerow({"run_started_utc": iso(started), "run_finished_utc": iso(finished),
                    "ornn_series": len(res["series"]), "new_series": " ".join(res["new"]),
                    "series_with_markets": " ".join(sorted(res["found"])), "open_markets": res["n_open"],
                    "unopened_markets": res["n_unopened"], "errors": " | ".join(res["errors"])[:500]})
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    res = run(KalshiClient(min_interval=0.4), args.out)
    print(f"{len(res['series'])} Ornn series; {res['n_open']} open and {res['n_unopened']} scheduled markets; "
          f"new series: {res['new'] or 'none'}; errors: {len(res['errors'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
