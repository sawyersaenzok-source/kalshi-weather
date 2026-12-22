"""Download archived GFS MOS and NBM forecasts of the Central Park (KNYC) daily high.

Source: Iowa Environmental Mesonet (IEM) MOS archive, which keeps every model
run with its run time. For each target day D the script keeps every run from
18Z two days before through 13Z on D. Each row records:

- runtime_utc: when the model run started.
- issue_day_offset: date of available_at in local standard time minus the
  target day (-1 = published the day before, 0 = published on the day).
- available_at_utc: runtime plus a safety margin for publication delay. Only
  compare a forecast with market prices timestamped after this. IEM does not
  record when bulletins were actually published, so the margins are
  deliberately generous; see PUBLISH_LAG.
- daytime_max_f: the official MOS max (GFS n_x, NBM txn). It covers daytime
  only (about 7 AM to 7 PM local standard time), labelled at 00Z on D+1.
- max_hourly_in_climate_day_f: highest 3-hourly forecast temperature inside
  the settlement climate day (see CLIMATE_WINDOWS). Partial when the run starts
  inside the window; hourly_points_in_window shows how many points it used.

The two maxima are kept separate on purpose; how to combine them is decided
when comparing with the market.

Usage:
    python -m kalshi_weather.forecasts --days 365
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

IEM_MOS_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/mos.py"
USER_AGENT = "kalshi-weather-paper-bot/0.1 (research; read-only)"
STATION = "KNYC"

# model -> (column holding the daytime max/min, column holding its spread or None)
MODELS = {"GFS": ("n_x", None), "NBS": ("txn", "xnd")}

# Conservative delay from model run time to public availability of the text
# bulletin. Not measured: IEM's archive stamps bulletins with the run time.
PUBLISH_LAG = {"GFS": timedelta(hours=5), "NBS": timedelta(hours=3)}

# Settlement climate day per period: (first market date, last market date,
# settlement source, UTC offset of the day window in hours).
# Both periods use midnight-to-midnight local STANDARD time (UTC-5, all year):
#  - NWS period: the NWS Daily Climate Report (CLI) is defined in standard time.
#    Checked: on 158 DST days, hourly obs in a local-clock window exceeded the
#    settled high by >=2F on 3 days; obs in the standard-time window never did.
#  - TWC period: rules point to TWC's "Daily Climate Report" for Central Park;
#    settled highs equal the NWS CLI high on 125/125 days (79 during DST). The
#    rules themselves do not define the window.
CLIMATE_WINDOWS = [
    (date.min, date(2026, 8, 13), "NWS CLI", -5),
    (date(2026, 8, 14), date.max, "The Weather Company (CLI)", -5),
]

FORECAST_COLUMNS = [
    "target_date", "model", "runtime_utc", "available_at_utc",
    "issue_day_offset", "settlement_period", "climate_window_start_utc",
    "climate_window_end_utc", "daytime_max_f", "daytime_max_valid_utc",
    "daytime_max_sd_f", "max_hourly_in_climate_day_f",
    "hourly_points_in_window", "hourly_points_expected",
]

log = logging.getLogger("kalshi_weather.forecasts")


def _fmt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


def _parse_iem_time(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def _num(s: str | None) -> float | None:
    return float(s) if s not in (None, "") else None


def climate_window(d: date) -> tuple[datetime, datetime, str]:
    for first, last, source, offset in CLIMATE_WINDOWS:
        if first <= d <= last:
            start = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) - timedelta(hours=offset)
            return start, start + timedelta(days=1), source
    raise ValueError(f"no climate window defined for {d}")


# ---------------------------------------------------------------- download

class IEMClient:
    def __init__(self, min_interval: float = 12.0, session: requests.Session | None = None):
        self.min_interval = min_interval
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._last = 0.0

    def mos_csv(self, model: str, sts: datetime, ets: datetime, retries: int = 6,
                station: str = STATION, timeout: float | tuple = 180, delay: float = 30.0) -> str:
        params = {"station": station, "model": model, "sts": sts.strftime("%Y-%m-%dT%H:%MZ"),
                  "ets": ets.strftime("%Y-%m-%dT%H:%MZ"), "format": "csv"}
        for attempt in range(retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self.session.get(IEM_MOS_URL, params=params, timeout=timeout)
            except requests.RequestException as e:
                if attempt == retries:
                    raise
                log.warning("network error (%s); retrying in %.0fs", e, delay)
            else:
                if r.status_code != 429 and r.status_code < 500:
                    r.raise_for_status()
                    return r.text
                if attempt == retries:
                    r.raise_for_status()
                log.warning("HTTP %s from IEM; retrying in %.0fs", r.status_code, delay)
            time.sleep(delay)
            delay = min(delay * 2, 600)
        raise RuntimeError("unreachable")


def parse_mos_csv(text: str) -> list[dict]:
    return [r for r in csv.DictReader(io.StringIO(text)) if r.get("runtime")]


# ------------------------------------------------------------------ build

def forecast_rows(model: str, mos_rows: list[dict], targets: list[date]) -> list[dict]:
    """One row per (target day, model run) that says anything about that day."""
    max_col, sd_col = MODELS[model]
    runs: dict[datetime, list[dict]] = {}
    for r in mos_rows:
        runs.setdefault(_parse_iem_time(r["runtime"]), []).append(r)

    out = []
    for d in targets:
        w_start, w_end, source = climate_window(d)
        first_run = datetime(d.year, d.month, d.day, 18, tzinfo=timezone.utc) - timedelta(days=2)
        last_run = datetime(d.year, d.month, d.day, 13, tzinfo=timezone.utc)
        max_valid = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(days=1)  # 00Z D+1
        # 3-hourly forecast times inside the window
        expected = sum(1 for h in range(24) if (w_start + timedelta(hours=h)).hour % 3 == 0)

        for rt in sorted(runs):
            if not (first_run <= rt <= last_run):
                continue
            day_max = day_sd = None
            hourly = []
            for r in runs[rt]:
                ft = _parse_iem_time(r["ftime"])
                if ft == max_valid:
                    day_max = _num(r.get(max_col))
                    day_sd = _num(r.get(sd_col)) if sd_col else None
                t = _num(r.get("tmp"))
                if t is not None and w_start <= ft < w_end and ft > rt:
                    hourly.append(t)
            if day_max is None and not hourly:
                continue
            # publication date in local standard time, relative to the target
            # day: -1 = issued the day before, 0 = issued on the day
            offset = ((rt + PUBLISH_LAG[model] + timedelta(hours=-5)).date() - d).days
            out.append({
                "target_date": d.isoformat(), "model": model,
                "runtime_utc": _fmt(rt), "available_at_utc": _fmt(rt + PUBLISH_LAG[model]),
                "issue_day_offset": offset, "settlement_period": source,
                "climate_window_start_utc": _fmt(w_start), "climate_window_end_utc": _fmt(w_end),
                "daytime_max_f": "" if day_max is None else day_max,
                "daytime_max_valid_utc": _fmt(max_valid) if day_max is not None else "",
                "daytime_max_sd_f": "" if day_sd is None else day_sd,
                "max_hourly_in_climate_day_f": max(hourly) if hourly else "",
                "hourly_points_in_window": len(hourly), "hourly_points_expected": expected,
            })
    return out


def run(start: date, end: date, out_dir: Path, client: IEMClient | None = None,
        chunk_days: int = 31) -> dict:
    client = client or IEMClient()
    targets = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    rows = []
    for model in MODELS:
        mos = []
        c = start
        while c <= end:
            c_end = min(c + timedelta(days=chunk_days - 1), end)
            sts = datetime(c.year, c.month, c.day, 18, tzinfo=timezone.utc) - timedelta(days=2)
            ets = datetime(c_end.year, c_end.month, c_end.day, 13, tzinfo=timezone.utc)
            text = client.mos_csv(model, sts, ets)
            part = parse_mos_csv(text)
            log.info("%s %s..%s: %d rows", model, c, c_end, len(part))
            mos.extend(part)
            c = c_end + timedelta(days=1)
        rows.extend(forecast_rows(model, mos, targets))
    rows.sort(key=lambda r: (r["target_date"], r["model"], r["runtime_utc"]))

    path = out_dir / f"knyc_mos_{start:%Y%m%d}_{end:%Y%m%d}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FORECAST_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return {"path": path, "rows": rows, "targets": targets}


def coverage_report(rows: list[dict], targets: list[date]) -> list[str]:
    """Target days lacking a day-before or same-day run with a daytime max, per model."""
    lines = []
    for model in MODELS:
        for offset, label in ((-1, "day-before"), (0, "same-day")):
            have = {r["target_date"] for r in rows if r["model"] == model
                    and r["issue_day_offset"] == offset and r["daytime_max_f"] != ""}
            missing = [d.isoformat() for d in targets if d.isoformat() not in have]
            lines.append(f"{model} {label}: {len(targets) - len(missing)}/{len(targets)} days"
                         + (f"; missing {missing[:10]}{' ...' if len(missing) > 10 else ''}" if missing else ""))
    return lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", type=int, default=365, help="target days ending yesterday (UTC)")
    p.add_argument("--end", type=date.fromisoformat, help="last target date (default: yesterday)")
    p.add_argument("--out-dir", type=Path, default=Path("data"))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    end = args.end or (datetime.now(timezone.utc).date() - timedelta(days=1))
    start = end - timedelta(days=args.days - 1)
    res = run(start, end, args.out_dir)
    print(f"\n{len(res['rows'])} forecast rows -> {res['path']}")
    for line in coverage_report(res["rows"], res["targets"]):
        print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
