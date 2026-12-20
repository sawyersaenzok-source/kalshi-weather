"""Census of every Kalshi series: settled markets, volume, settlement source, listing frequency.

Read-only: public market-data endpoints only, never order endpoints.

  series  GET /series (all categories, with settlement sources and frequency)
  live    GET /markets?status=settled, one settlement day at a time, for markets
          settled at/after Kalshi's historical cutoff
  hist    GET /historical/markets, newest first, back to the window start (this
          endpoint ignores time filters, so it's one long cursor walk)
  open    GET /markets?status=open, one snapshot of current quotes

Multivariate (parlay) markets are excluded (mve_filter=exclude). Each stage saves
to data/series_scan/ and is skipped or resumed if already there. The cutoff is
fixed on the first run, so a market is counted once even if the cutoff moves.

Daily volume is an ESTIMATE: market listings give lifetime volume only, so each
market's volume is spread evenly over the UTC days it was open. A series' median
is taken over the days in the window when at least one of its markets was open.

    python -m kalshi_weather.series_scan --days 183
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import pickle
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kalshi_weather.history import KalshiClient, parse_ts

log = logging.getLogger("kalshi_weather.series_scan")
OUT = Path("data/series_scan")
DAY = 86400
# Compact market rows are kept for everything except these (millions of rows, no use here).
SKIP_ROWS_CATEGORIES = {"Sports", "Crypto"}
ROW_COLUMNS = ["ticker", "event_ticker", "open_time", "close_time", "settlement_ts", "result",
               "expiration_value", "strike_type", "floor_strike", "cap_strike", "volume_fp"]


class SharedClient(KalshiClient):
    """KalshiClient whose instances share one request-rate limit across threads."""
    INTERVAL = 0.36
    _lock = threading.Lock()
    _next = 0.0

    def __init__(self):
        super().__init__(min_interval=0.0)

    def get(self, path, params=None, retries: int = 8):
        with SharedClient._lock:
            wait = SharedClient._next - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            SharedClient._next = time.monotonic() + self.INTERVAL
        return super().get(path, params, retries)


def new_agg() -> dict:
    return {"markets": 0, "traded": 0, "volume": 0.0, "events": set(), "days": defaultdict(float),
            "settle_days": set(), "sample": None, "recent": []}


def series_of(event_ticker: str, known: set[str]) -> str:
    """Series ticker from an event ticker: longest known prefix, else the first part."""
    parts = event_ticker.split("-")
    for i in range(len(parts), 0, -1):
        s = "-".join(parts[:i])
        if s in known:
            return s
    s = "KX" + parts[0]
    return s if s in known else parts[0]


def spread_volume(days: dict, opened: float, closed: float, volume: float, lo: float, hi: float) -> None:
    """Add volume to each UTC day in [opened, closed], evenly, keeping only days in [lo, hi)."""
    a, b = int(opened // DAY), int(max(closed - 1, opened) // DAY)
    per = volume / (b - a + 1)
    for d in range(max(a, int(lo // DAY)), min(b, int((hi - 1) // DAY)) + 1):
        days[d] += per


def add_market(agg: dict, m: dict, lo: float, hi: float) -> None:
    vol = float(m.get("volume_fp") or 0)
    settled = parse_ts(m["settlement_ts"]).timestamp()
    agg["markets"] += 1
    agg["traded"] += vol > 0
    agg["volume"] += vol
    agg["events"].add(m["event_ticker"])
    agg["settle_days"].add(int(settled // DAY))
    if m.get("open_time") and m.get("close_time"):
        spread_volume(agg["days"], parse_ts(m["open_time"]).timestamp(),
                      parse_ts(m["close_time"]).timestamp(), vol, lo, hi)
    if agg["sample"] is None or settled > agg["sample"]["_ts"]:
        agg["sample"] = {"_ts": settled, "ticker": m["ticker"], "title": m.get("title", ""),
                         "rules_primary": m.get("rules_primary", ""),
                         "rules_secondary": m.get("rules_secondary", ""),
                         "open_time": m.get("open_time"), "close_time": m.get("close_time"),
                         "settlement_ts": m["settlement_ts"],
                         "expiration_value": m.get("expiration_value")}
    agg["recent"].append((vol, m["ticker"], m.get("open_time"), m.get("close_time")))
    agg["recent"].sort(reverse=True)
    del agg["recent"][8:]


def merge(a: dict, b: dict) -> None:
    for k in ("markets", "traded", "volume"):
        a[k] += b[k]
    for k in ("events", "settle_days"):
        a[k] |= b[k]
    for d, v in b["days"].items():
        a["days"][d] += v
    if b["sample"] and (a["sample"] is None or b["sample"]["_ts"] > a["sample"]["_ts"]):
        a["sample"] = b["sample"]
    a["recent"] = sorted(a["recent"] + b["recent"], reverse=True)[:8]


def _save(path: Path, obj) -> None:
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wb", compresslevel=3) as f:
        pickle.dump(obj, f)
    tmp.replace(path)


def load_pickle(path: Path):
    with gzip.open(path, "rb") as f:
        return pickle.load(f)


def _write_rows(path: Path, rows: list[dict]) -> None:
    with gzip.open(path, "wt", newline="", encoding="utf-8", compresslevel=4) as f:
        w = csv.DictWriter(f, fieldnames=ROW_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


class Scan:
    def __init__(self, out: Path, days: int):
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        (out / "rows").mkdir(exist_ok=True)
        self.client = SharedClient()
        meta = out / "meta.json"
        if not meta.exists():
            now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
            cutoff = self.client.get("/historical/cutoff")["market_settled_ts"]
            meta.write_text(json.dumps({"since": (now - timedelta(days=days)).isoformat(),
                                        "until": now.isoformat(), "cutoff": cutoff}))
        info = json.loads(meta.read_text())
        self.lo, self.hi, self.cut = (parse_ts(info[k]).timestamp() for k in ("since", "until", "cutoff"))
        series = out / "series.json"
        if not series.exists():
            data = self.client.get("/series", {"include_volume": "true"})["series"]
            series.write_text(json.dumps(data))
        self.series = {s["ticker"]: s for s in json.loads(series.read_text())}
        self.known = set(self.series)

    def _consume(self, markets, aggs, rows, lo, hi):
        for m in markets:
            st = m.get("settlement_ts")
            if not st or not (lo <= parse_ts(st).timestamp() < hi):
                continue
            s = series_of(m["event_ticker"], self.known)
            if s not in aggs:
                aggs[s] = new_agg()
            add_market(aggs[s], m, self.lo, self.hi)
            if self.series.get(s, {}).get("category") not in SKIP_ROWS_CATEGORIES:
                rows.append(m)

    def live(self):
        client = SharedClient()
        t = max(self.cut, self.lo)
        while t < self.hi:
            end = min(t - t % DAY + DAY, self.hi)
            name = f"live_{datetime.fromtimestamp(t, timezone.utc):%Y%m%d}"
            path = self.out / f"{name}.pkl.gz"
            if not path.exists():
                aggs, rows = {}, []
                self._consume(client.paginate("/markets", {
                    "status": "settled", "mve_filter": "exclude", "limit": 1000,
                    "min_settled_ts": int(t) - 1, "max_settled_ts": int(end) + 1}), aggs, rows, t, end)
                _write_rows(self.out / "rows" / f"{name}.csv.gz", rows)
                _save(path, aggs)
                log.info("%s: %d markets, %d series", name, sum(a["markets"] for a in aggs.values()), len(aggs))
            t = end

    def hist(self, pages_per_part: int = 300):
        client = SharedClient()
        state_path = self.out / "hist_state.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else {"cursor": "", "part": 0, "done": False}
        hi = min(self.cut, self.hi)
        while not state["done"]:
            aggs, rows, oldest = {}, [], None
            for _ in range(pages_per_part):
                params = {"limit": 1000, "mve_filter": "exclude"}
                if state["cursor"]:
                    params["cursor"] = state["cursor"]
                d = client.get("/historical/markets", params)
                ms = d.get("markets", [])
                self._consume(ms, aggs, rows, self.lo, hi)
                state["cursor"] = d.get("cursor") or ""
                ts = [m["settlement_ts"] for m in ms if m.get("settlement_ts")]
                oldest = max(ts) if ts else oldest   # whole page older than the window -> stop
                if not state["cursor"] or (ts and parse_ts(max(ts)).timestamp() < self.lo):
                    state["done"] = True
                    break
            name = f"hist_{state['part']:04d}"
            _write_rows(self.out / "rows" / f"{name}.csv.gz", rows)
            _save(self.out / f"{name}.pkl.gz", aggs)
            state["part"] += 1
            state_path.write_text(json.dumps(state))
            log.info("%s: %d markets, reached %s", name, sum(a["markets"] for a in aggs.values()), oldest)

    def open_quotes(self):
        path = self.out / "open_quotes.json"
        if path.exists():
            return
        client = SharedClient()
        out = defaultdict(list)
        for m in client.paginate("/markets", {"status": "open", "mve_filter": "exclude", "limit": 1000}):
            out[series_of(m["event_ticker"], self.known)].append(
                [m["ticker"], m.get("yes_bid_dollars"), m.get("yes_ask_dollars"), m.get("volume_fp"),
                 m.get("volume_24h_fp"), m.get("open_interest_fp"), m.get("open_time"), m.get("close_time")])
        path.write_text(json.dumps({"taken_utc": datetime.now(timezone.utc).isoformat(), "series": out}))
        log.info("open: %d markets, %d series", sum(map(len, out.values())), len(out))


def load_aggs(out: Path) -> dict[str, dict]:
    total: dict[str, dict] = {}
    for p in sorted(out.glob("live_*.pkl.gz")) + sorted(out.glob("hist_*.pkl.gz")):
        for s, a in load_pickle(p).items():
            if s in total:
                merge(total[s], a)
            else:
                total[s] = a
    return total


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=183)
    ap.add_argument("--out-dir", type=Path, default=OUT)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    scan = Scan(args.out_dir, args.days)
    scan.open_quotes()
    errors = []

    def guard(fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - report after both threads stop
            log.exception("stage failed")
            errors.append(e)

    threads = [threading.Thread(target=guard, args=(f,)) for f in (scan.live, scan.hist)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
