"""Download free daily wholesale prices from the EIA API v2 (petroleum spot prices).

EIA publishes no NY Harbor or Gulf Coast *RBOB* spot price. Its daily spot
gasoline series for those hubs are conventional regular gasoline, which is
what we use. Los Angeles is the only RBOB spot series, and is included as an
extra. (EIA's NY Harbor RBOB futures series ended on 2024-04-05.)

  EER_EPMRU_PF4_Y35NY_DPG  NY Harbor conventional regular gasoline spot ($/gal)
  EER_EPMRU_PF4_RGC_DPG    Gulf Coast conventional regular gasoline spot ($/gal)
  RWTC                     WTI Cushing spot ($/bbl)
  EER_EPMRR_PF4_Y05LA_DPG  Los Angeles RBOB regular gasoline spot ($/gal)

The API needs a key: set EIA_API_KEY in .env (free from eia.gov/opendata).
Without one, EIA's shared DEMO_KEY is used, which is heavily rate-limited but
enough for these few requests. The key is never logged.

Values are trading-day closes, but EIA releases them once a week, on Wednesday
afternoon (see published_through), so the newest one is 1 to 10 days old.

    python -m kalshi_weather.eia --start 2025-11-01
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

API_URL = "https://api.eia.gov/v2/petroleum/pri/spt/data/"
USER_AGENT = "kalshi-weather-paper-bot/0.1 (research; read-only public data)"
PAGE = 5000

SERIES = {
    "EER_EPMRU_PF4_Y35NY_DPG": "nyh_conv_gas",
    "EER_EPMRU_PF4_RGC_DPG": "usgc_conv_gas",
    "RWTC": "wti",
    "EER_EPMRR_PF4_Y05LA_DPG": "la_rbob",
}
COLUMNS = ["date", "series_id", "name", "value", "units", "description"]

log = logging.getLogger("kalshi_weather.eia")


# Release schedule, read from the "Release Date" and newest column on Internet
# Archive captures of EIA's spot price page (pet_pri_spt_s1_d), 2026-03-18 to
# 2026-10-21. Releases are on Wednesdays, or Thursday in some holiday weeks.
# Captures at 11:59 ET still show the old release and one at 14:33 ET the new
# one, so a release counts as available from 16:00 ET. Each release runs through
# 2 days earlier up to 2026-08-05 and through the day before from 08-12.
# After 10-21 the same pattern is assumed; 11-12 (after Veterans Day) is a guess
# on the late side.
MOVED_RELEASES = {date(2026, 5, 27): date(2026, 5, 28), date(2026, 9, 9): date(2026, 9, 10),
                  date(2026, 10, 14): date(2026, 10, 15), date(2026, 11, 11): date(2026, 11, 12)}
SHORTER_LAG_FROM = date(2026, 8, 12)
RELEASE_HOUR_ET = 16


def published_through(at: datetime) -> date:
    """Date of the newest spot price EIA had published by `at` (timezone-aware)."""
    et = at.astimezone(ZoneInfo("America/New_York"))
    wed = et.date() - timedelta(days=(et.date().weekday() - 2) % 7)
    while True:
        rel = MOVED_RELEASES.get(wed, wed)
        if et >= datetime(rel.year, rel.month, rel.day, RELEASE_HOUR_ET, tzinfo=et.tzinfo):
            return rel - timedelta(days=1 if rel >= SHORTER_LAG_FROM else 2)
        wed -= timedelta(days=7)


def api_key() -> str:
    load_dotenv()
    return os.environ.get("EIA_API_KEY") or "DEMO_KEY"


def fetch_series(series_id: str, start: str, end: str | None = None,
                 session: requests.Session | None = None, key: str | None = None,
                 retries: int = 4) -> list[dict]:
    """All daily rows for one series between start and end (inclusive), oldest first."""
    s = session or requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    key = key or api_key()
    rows, offset = [], 0
    while True:
        params = {
            "frequency": "daily", "data[0]": "value", "facets[series][]": series_id,
            "start": start, "sort[0][column]": "period", "sort[0][direction]": "asc",
            "offset": offset, "length": PAGE, "api_key": key,
        }
        if end:
            params["end"] = end
        for attempt in range(retries + 1):
            r = s.get(API_URL, params=params, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == retries:
                    r.raise_for_status()
                wait = 5 * 2 ** attempt
                log.warning("EIA HTTP %s for %s; retrying in %ds", r.status_code, series_id, wait)
                time.sleep(wait)
                continue
            r.raise_for_status()
            break
        resp = r.json()["response"]
        data = resp.get("data", [])
        rows.extend(data)
        offset += len(data)
        if not data or offset >= int(resp.get("total", 0)):
            return rows


def to_rows(series_id: str, data: list[dict]) -> list[dict]:
    out = []
    for d in data:
        if d.get("value") in (None, ""):
            continue
        out.append({"date": d["period"], "series_id": series_id, "name": SERIES.get(series_id, series_id),
                    "value": d["value"], "units": d.get("units", ""),
                    "description": d.get("series-description", "")})
    return out


def load_wide(path: Path) -> dict[str, dict[str, float]]:
    """{name: {date: value}} with WTI converted to $/gal (÷ 42) so all are comparable."""
    out: dict[str, dict[str, float]] = {}
    with Path(path).open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            v = float(r["value"])
            if "BBL" in r["units"].upper():
                v /= 42.0
            out.setdefault(r["name"], {})[r["date"]] = v
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="2025-11-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--out", type=Path, default=Path("data/gas/eia_spot_daily.csv"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    rows = []
    for sid in SERIES:
        data = fetch_series(sid, args.start, args.end)
        got = to_rows(sid, data)
        log.info("%s (%s): %d days, %s .. %s", sid, SERIES[sid], len(got),
                 got[0]["date"] if got else "-", got[-1]["date"] if got else "-")
        rows.extend(got)
        time.sleep(1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} rows -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
