"""Download settled Kalshi NYC daily-high markets and their hourly price history.

Read-only: uses Kalshi's public market-data endpoints, never order endpoints.

Markets that settled before Kalshi's historical cutoff (GET /historical/cutoff)
are only served by the /historical endpoints; newer ones by the live endpoints.
Both are queried and merged by ticker.

Usage:
    python -m kalshi_weather.history --days 365
"""

from __future__ import annotations

import argparse
import csv
import logging
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
USER_AGENT = "kalshi-weather-paper-bot/0.1 (research; read-only market data)"
SERIES = "KXHIGHNY"
CANDLE_PERIOD_MIN = 60

log = logging.getLogger("kalshi_weather.history")

MARKET_COLUMNS = [
    "ticker", "event_ticker", "market_date", "strike_type", "floor_strike",
    "cap_strike", "yes_low_f", "yes_high_f", "yes_sub_title", "result",
    "expiration_value", "settlement_value_dollars", "open_time", "close_time",
    "settlement_ts", "volume_fp", "open_interest_fp", "last_price_dollars",
    "station", "settlement_source", "rules_primary", "rules_secondary",
    "endpoint",
]

CANDLE_COLUMNS = [
    "ticker", "event_ticker", "end_period_ts", "end_period_utc",
    "yes_bid_open", "yes_bid_high", "yes_bid_low", "yes_bid_close",
    "yes_ask_open", "yes_ask_high", "yes_ask_low", "yes_ask_close",
    "price_open", "price_high", "price_low", "price_close", "price_mean",
    "price_previous", "volume", "open_interest",
]


# ---------------------------------------------------------------- HTTP client

class KalshiClient:
    def __init__(self, base_url: str = BASE_URL, min_interval: float = 0.35,
                 session: requests.Session | None = None):
        self.base_url = base_url
        self.min_interval = min_interval
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._last = 0.0

    def get(self, path: str, params: dict | None = None, retries: int = 6) -> dict:
        delay = 1.0
        for attempt in range(retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self.session.get(self.base_url + path, params=params, timeout=30)
            except requests.RequestException as e:
                if attempt == retries:
                    raise
                log.warning("network error on %s (%s); retrying in %.0fs", path, e, delay)
            else:
                if r.status_code == 429 or r.status_code >= 500:
                    if attempt == retries:
                        r.raise_for_status()
                    log.warning("HTTP %s on %s; retrying in %.0fs", r.status_code, path, delay)
                else:
                    r.raise_for_status()
                    return r.json()
            time.sleep(delay)
            delay = min(delay * 2, 60)
        raise RuntimeError("unreachable")

    def paginate(self, path: str, params: dict, key: str = "markets"):
        params = dict(params)
        while True:
            data = self.get(path, params)
            yield from data.get(key, [])
            cursor = data.get("cursor")
            if not cursor:
                return
            params["cursor"] = cursor


# ------------------------------------------------------------------ parsing

def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def market_date(event_ticker: str) -> date | None:
    """KXHIGHNY-26DEC16 -> 2026-12-16 (the climate day the market covers)."""
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})$", event_ticker)
    if not m or m.group(2) not in _MONTHS:
        return None
    return date(2000 + int(m.group(1)), _MONTHS[m.group(2)], int(m.group(3)))


_SOURCE_RE = re.compile(
    r"\b(?:according to|as reported by)\s+(.+?)(?:,\s*|\s+)(?:then|is)\b", re.I)
_STATION_RE = re.compile(r"\brecorded (?:at|in) (.+?) for\b", re.I)


def settlement_source(rules: str) -> str:
    m = _SOURCE_RE.search(rules or "")
    return m.group(1).strip() if m else ""


def station(rules: str) -> str:
    m = _STATION_RE.search(rules or "")
    return m.group(1).strip() if m else ""


def yes_range(m: dict) -> tuple[int | None, int | None]:
    """Whole-degree °F range (inclusive) for which the contract pays YES.

    Derived from strike_type and strikes, then checked against yes_sub_title
    so a change in Kalshi's convention is caught instead of silently mis-scored.
    """
    st, lo, hi = m.get("strike_type"), m.get("floor_strike"), m.get("cap_strike")
    if st == "between":
        rng = (int(lo), int(hi))
    elif st == "greater":
        rng = (int(lo) + 1, None)        # "> floor"  -> floor+1 or above
    elif st == "less":
        rng = (None, int(hi) - 1)        # "< cap"    -> cap-1 or below
    else:
        return (None, None)
    nums = [int(n) for n in re.findall(r"-?\d+", m.get("yes_sub_title") or "")]
    expected = [n for n in rng if n is not None]
    if nums != expected:
        log.warning("%s: yes_sub_title %r disagrees with derived range %s",
                    m.get("ticker"), m.get("yes_sub_title"), rng)
    return rng


def market_row(m: dict, endpoint: str) -> dict:
    lo, hi = yes_range(m)
    d = market_date(m["event_ticker"])
    rules = m.get("rules_primary", "")
    row = {c: m.get(c, "") for c in MARKET_COLUMNS}
    row.update(
        market_date=d.isoformat() if d else "",
        yes_low_f="" if lo is None else lo,
        yes_high_f="" if hi is None else hi,
        station=station(rules),
        settlement_source=settlement_source(rules),
        endpoint=endpoint,
    )
    return {k: ("" if v is None else v) for k, v in row.items()}


def _pick(d: dict | None, name: str):
    """Live candles use 'close_dollars'; historical candles use 'close'."""
    if not d:
        return ""
    v = d.get(f"{name}_dollars", d.get(name))
    return "" if v is None else v


def candle_row(ticker: str, event_ticker: str, c: dict) -> dict:
    ts = int(c["end_period_ts"])
    row = {
        "ticker": ticker, "event_ticker": event_ticker, "end_period_ts": ts,
        "end_period_utc": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "volume": c.get("volume_fp", c.get("volume", "")),
        "open_interest": c.get("open_interest_fp", c.get("open_interest", "")),
    }
    for side in ("yes_bid", "yes_ask"):
        for f in ("open", "high", "low", "close"):
            row[f"{side}_{f}"] = _pick(c.get(side), f)
    for f in ("open", "high", "low", "close", "mean", "previous"):
        row[f"price_{f}"] = _pick(c.get("price"), f)
    return row


# --------------------------------------------------------------- download

def fetch_settled_markets(client: KalshiClient, series: str, since: datetime):
    """Return [(market, endpoint)] settled at/after `since`, deduplicated by ticker."""
    found: dict[str, tuple[dict, str]] = {}
    min_ts = int(since.timestamp())
    for m in client.paginate("/markets", {"series_ticker": series, "status": "settled",
                                          "min_settled_ts": min_ts, "limit": 1000}):
        found[m["ticker"]] = (m, "live")
    for m in client.paginate("/historical/markets", {"series_ticker": series, "limit": 1000}):
        st = parse_ts(m.get("settlement_ts"))
        if st and st >= since and m["ticker"] not in found:
            found[m["ticker"]] = (m, "historical")
    return sorted(found.values(), key=lambda x: (x[0]["event_ticker"], x[0]["ticker"]))


def fetch_candles(client: KalshiClient, series: str, m: dict, endpoint: str) -> list[dict]:
    start = parse_ts(m["open_time"]) - timedelta(hours=1)
    end = parse_ts(m["close_time"]) + timedelta(hours=1)
    params = {"start_ts": int(start.timestamp()), "end_ts": int(end.timestamp()),
              "period_interval": CANDLE_PERIOD_MIN}
    paths = {
        "live": f"/series/{series}/markets/{m['ticker']}/candlesticks",
        "historical": f"/historical/markets/{m['ticker']}/candlesticks",
    }
    order = [endpoint, "historical" if endpoint == "live" else "live"]
    for ep in order:  # the cutoff moves, so fall back to the other endpoint
        try:
            candles = client.get(paths[ep], params).get("candlesticks", [])
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (400, 404):
                continue
            raise
        if candles:
            return candles
    return []


def source_changes(rows: list[dict]) -> list[dict]:
    """Dates where the settlement source or station differs from the previous day."""
    by_date: dict[str, set] = {}
    for r in rows:
        by_date.setdefault(r["market_date"], set()).add((r["settlement_source"], r["station"]))
    changes, prev = [], None
    for d in sorted(by_date):
        cur = by_date[d]
        if prev is not None and cur != prev:
            changes.append({"date": d, "from": sorted(prev), "to": sorted(cur)})
        prev = cur
    return changes


def write_csv(path: Path, columns: list[str], rows) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for r in rows:
            w.writerow(r)
            n += 1
    return n


def run(days: int, out_dir: Path, series: str = SERIES, client: KalshiClient | None = None,
        row_fn=None, columns: list[str] | None = None) -> dict:
    """Download one series. row_fn/columns override the weather market row (e.g. gas_history)."""
    row_fn = row_fn or market_row
    columns = columns or MARKET_COLUMNS
    client = client or KalshiClient()
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    cutoff = client.get("/historical/cutoff").get("market_settled_ts")
    log.info("historical cutoff (market_settled_ts): %s", cutoff)

    markets = fetch_settled_markets(client, series, since)
    log.info("%d settled %s markets since %s", len(markets), series, since.date())
    market_rows = [row_fn(m, ep) for m, ep in markets]

    suffix = f"{series.lower()}_{since:%Y%m%d}_{now:%Y%m%d}"
    markets_csv = out_dir / f"{suffix}_markets.csv"
    candles_csv = out_dir / f"{suffix}_candles_1h.csv"
    write_csv(markets_csv, columns, market_rows)

    def candle_rows():
        for i, (m, ep) in enumerate(markets, 1):
            cs = fetch_candles(client, series, m, ep)
            if not cs:
                log.warning("%s: no candles", m["ticker"])
            if i % 50 == 0 or i == len(markets):
                log.info("candles %d/%d", i, len(markets))
            for c in cs:
                yield candle_row(m["ticker"], m["event_ticker"], c)

    n_candles = write_csv(candles_csv, CANDLE_COLUMNS, candle_rows())
    return {"markets_csv": markets_csv, "candles_csv": candles_csv,
            "n_markets": len(market_rows), "n_candles": n_candles,
            "changes": source_changes(market_rows) if "station" in columns else [],
            "rows": market_rows}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", type=int, default=365, help="look-back window by settlement time")
    p.add_argument("--series", default=SERIES)
    p.add_argument("--out-dir", type=Path, default=Path("data"))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    res = run(args.days, args.out_dir, args.series)
    print(f"\n{res['n_markets']} markets -> {res['markets_csv']}")
    print(f"{res['n_candles']} hourly candles -> {res['candles_csv']}")
    sources = sorted({(r["settlement_source"], r["station"]) for r in res["rows"]})
    print("\nSettlement source / station seen:")
    for s, st in sources:
        dates = [r["market_date"] for r in res["rows"] if (r["settlement_source"], r["station"]) == (s, st)]
        print(f"  {s or '(unparsed)'} | {st or '(unparsed)'}: {min(dates)} .. {max(dates)}")
    if res["changes"]:
        print("\nChanges:")
        for c in res["changes"]:
            print(f"  {c['date']}: {c['from']} -> {c['to']}")
    else:
        print("\nNo change in settlement source or station during the window.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
