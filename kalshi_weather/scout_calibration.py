"""Calibration check on the scouting shortlist (see FINDINGS.md section 10). No model.

Same check as calibration.py / gas_calibration.py: take each contract's YES ask at
fixed times, bucket by price, compare the average ask with how often it settled YES
per Kalshi's `result`. Contracts in one event share an outcome, so intervals
resample whole settlement dates (sibling series on one date are kept together).

Fixed before any result was seen:
  * Snapshots are relative to the event's scheduled end: the latest close_time among
    its markets. Threshold markets close early once they are hit, so timing from a
    market's own close would leak the outcome.
      early   halfway between the event's first open and its end
      late    3/4 of the way
      final   1 hour before the end
  * Only markets open at the snapshot count. Price is the last hourly candle at or
    before it, at most 2 hours old. An ask of $1.00 is no offer.
  * Up to MAX_MARKETS markets per candidate: whole events, evenly spaced in time.
  * "Tradable" = midpoint 10-90c, bid above 0, spread of 10c or less.

    python -m kalshi_weather.scout_calibration --download
    python -m kalshi_weather.scout_calibration
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from kalshi_weather.calibration import bucket, bucket_label, price_at
from kalshi_weather.history import KalshiClient, fetch_candles, parse_ts
from kalshi_weather.series_scan import OUT, series_of
from kalshi_weather.scout_candidates import CANDIDATES

log = logging.getLogger("kalshi_weather.scout_calibration")
MAX_MARKETS = 600
HOUR = 3600
SNAPS = ("early", "late", "final")
BOOT = 2000
SEED = 20261219
TIGHT = 0.10
GROUPS = [("0-10c", 0, 1), ("10-90c", 1, 9), ("90-100c", 9, 10)]


def sample_events(markets: list[dict], cap: int) -> list[dict]:
    """Whole events, evenly spaced by date, totalling at most about `cap` markets."""
    ev = defaultdict(list)
    for m in markets:
        ev[m["event_ticker"]].append(m)
    keys = sorted(ev, key=lambda e: (max(m["close_time"] for m in ev[e]), e))
    if len(markets) <= cap:
        return [m for e in keys for m in ev[e]]
    keep = max(1, int(len(keys) * cap / len(markets)))
    picked = [keys[int(i * len(keys) / keep)] for i in range(keep)]
    return [m for e in picked for m in ev[e]]


def event_windows(markets: list[dict]) -> dict[str, tuple[float, float]]:
    w: dict[str, tuple[float, float]] = {}
    for m in markets:
        o, c = parse_ts(m["open_time"]).timestamp(), parse_ts(m["close_time"]).timestamp()
        a, b = w.get(m["event_ticker"], (o, c))
        w[m["event_ticker"]] = (min(a, o), max(b, c))
    return w


def snapshot_times(first_open: float, end: float) -> dict[str, float]:
    life = end - first_open
    return {"early": first_open + 0.5 * life, "late": first_open + 0.75 * life, "final": end - HOUR}


def load_census_markets(series: set[str], known: set[str], out: Path = OUT) -> list[dict]:
    rows = {}
    for p in sorted((out / "rows").glob("*.csv.gz")):
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if series_of(r["event_ticker"], known) in series:
                    rows[r["ticker"]] = r
    return list(rows.values())


def _close(candle: dict, side: str):
    d = candle.get(side) or {}
    return d.get("close_dollars", d.get("close"))


def fetch_batched(client: KalshiClient, markets: list[dict]) -> dict[str, list[dict]]:
    """Hourly candles for recently settled markets, many per request (10,000-candle limit)."""
    def span(m):
        return (int(parse_ts(m["open_time"]).timestamp()) - HOUR, int(parse_ts(m["close_time"]).timestamp()) + HOUR)
    out: dict[str, list[dict]] = {}
    group: list[dict] = []
    lo = hi = 0

    def flush():
        if not group:
            return
        d = client.get("/markets/candlesticks", {"market_tickers": ",".join(m["ticker"] for m in group),
                                                 "start_ts": lo, "end_ts": hi, "period_interval": 60})
        for m in d.get("markets", []):
            out[m["market_ticker"]] = m.get("candlesticks", [])

    for m in sorted(markets, key=span):
        a, b = span(m)
        nlo, nhi = (min(lo, a), max(hi, b)) if group else (a, b)
        if group and ((len(group) + 1) * (nhi - nlo) / HOUR > 9000 or len(group) >= 100):
            flush()
            group, nlo, nhi = [], a, b
        group.append(m)
        lo, hi = nlo, nhi
    flush()
    return out


def download(out: Path) -> None:
    known = {s["ticker"] for s in json.loads((OUT / "series.json").read_text())}
    owner = {s: c["id"] for c in CANDIDATES for s in c["series"]}
    by = defaultdict(list)
    for m in load_census_markets(set(owner), known):
        if m["result"] in ("yes", "no") and m["open_time"] and m["close_time"]:
            by[owner[series_of(m["event_ticker"], known)]].append(m)
    client = KalshiClient(min_interval=0.4)
    cut = parse_ts(json.loads((OUT / "meta.json").read_text())["cutoff"]).timestamp()
    out.mkdir(parents=True, exist_ok=True)
    for c in CANDIDATES:
        path = out / f"{c['id']}.json.gz"
        if path.exists():
            continue
        windows = event_windows(by[c["id"]])
        pick = sample_events(by[c["id"]], MAX_MARKETS)
        log.info("%s: %d settled markets, using %d", c["id"], len(by[c["id"]]), len(pick))
        fetched = fetch_batched(client, [m for m in pick if parse_ts(m["settlement_ts"]).timestamp() >= cut])
        result = []
        for m in pick:
            s = series_of(m["event_ticker"], known)
            candles = fetched.get(m["ticker"]) or fetch_candles(
                client, s, m, "live" if parse_ts(m["settlement_ts"]).timestamp() >= cut else "historical")
            o, e = windows[m["event_ticker"]]
            result.append({**m, "series": s, "event_open": o, "event_end": e, "candles": [
                [int(x["end_period_ts"]), _close(x, "yes_bid"), _close(x, "yes_ask"),
                 x.get("volume_fp", x.get("volume"))] for x in candles]})
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(result, f)


def take(markets: list[dict]) -> list[dict]:
    rows = []
    for m in markets:
        o, c = parse_ts(m["open_time"]).timestamp(), parse_ts(m["close_time"]).timestamp()
        asks = [(t, a) for t, b, a, v in m["candles"] if a not in (None, "")]
        bids = [(t, b) for t, b, a, v in m["candles"] if b not in (None, "")]
        for name, at in snapshot_times(m["event_open"], m["event_end"]).items():
            if not (o < at < c):
                continue
            when = datetime.fromtimestamp(at, timezone.utc)
            a = price_at(asks, when)
            if a is None:
                rows.append({"snap": name, "status": "no candle"})
                continue
            b = price_at(bids, when)
            ask, bid = float(a[1]), float(b[1]) if b else 0.0
            rows.append({"snap": name, "status": "ok", "ticker": m["ticker"], "ask": ask, "bid": bid,
                         "date": datetime.fromtimestamp(m["event_end"], timezone.utc).date().isoformat(),
                         "win": int(m["result"] == "yes")})
    return rows


def boot_ci(rows: list[tuple[str, float]], boot: int = BOOT, seed: int = SEED):
    """Mean of x with a 95% interval resampling whole dates."""
    by = defaultdict(lambda: [0, 0.0])
    for d, x in rows:
        by[d][0] += 1
        by[d][1] += x
    vals = [by[d] for d in sorted(by)]
    rng = random.Random(seed)
    sims = []
    for _ in range(boot):
        p = rng.choices(vals, k=len(vals))
        sims.append(sum(v[1] for v in p) / sum(v[0] for v in p))
    sims.sort()
    return sum(x for _, x in rows) / len(rows), sims[int(.025 * boot)], sims[int(.975 * boot) - 1], len(by)


def is_tight(r: dict) -> bool:
    return (r["bid"] > 0 and 0.1 <= round((r["bid"] + r["ask"]) / 2, 6) < 0.9
            and round(r["ask"] - r["bid"], 6) <= TIGHT)


def stat(cid, snap, group, rows, versus):
    g, lo, hi, n = boot_ci([(r["date"], r["win"] - r[versus]) for r in rows])
    return {"candidate": cid, "snapshot": snap, "group": group, "versus": versus, "n": len(rows), "dates": n,
            "avg_price": round(sum(r[versus] for r in rows) / len(rows), 4),
            "settled_yes": round(sum(r["win"] for r in rows) / len(rows), 4),
            "gap": round(g, 4), "ci_low": round(lo, 4), "ci_high": round(hi, 4)}


def analyse(cid: str, markets: list[dict]) -> tuple[list[dict], dict]:
    allrows = take(markets)
    ok = [r for r in allrows if r["status"] == "ok"]
    table = []
    info = {"candidate": cid, "markets": len(markets), "events": len({m["event_ticker"] for m in markets})}
    for snap in SNAPS + ("all",):
        rs = [r for r in ok if snap in (r["snap"], "all")]
        offered = [r for r in rs if r["ask"] < 1]
        for label, lo, hi in GROUPS:
            g = [r for r in offered if lo <= bucket(Decimal(str(r["ask"]))) < hi]
            if g:
                table.append(stat(cid, snap, "ask " + label, g, "ask"))
        for b in range(10):
            g = [r for r in offered if bucket(Decimal(str(r["ask"]))) == b]
            if g and snap == "all":
                table.append(stat(cid, snap, "bucket " + bucket_label(b), g, "ask"))
        t = [r for r in rs if is_tight(r)]
        if t:
            table.append(stat(cid, snap, "tradable", t, "ask"))
            table.append(stat(cid, snap, "tradable", t, "bid"))
        two = [r for r in rs if r["bid"] > 0 and r["ask"] < 1]
        mids = [(min(max((r["bid"] + r["ask"]) / 2, 0), 1), r["win"]) for r in rs]
        info[f"{snap}_n"] = len(rs)
        info[f"{snap}_two_sided"] = len(two)
        info[f"{snap}_tradable"] = len(t)
        info[f"{snap}_spread"] = round(sorted(r["ask"] - r["bid"] for r in two)[len(two) // 2], 4) if two else ""
        info[f"{snap}_brier"] = round(sum((p - w) ** 2 for p, w in mids) / len(mids), 4) if mids else ""
    return table, info


def write(path: Path, rows: list[dict]) -> None:
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--dir", type=Path, default=Path("data/scout"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.download:
        download(args.dir)
    tables, infos = [], []
    for c in CANDIDATES:
        with gzip.open(args.dir / f"{c['id']}.json.gz", "rt", encoding="utf-8") as f:
            markets = json.load(f)
        t, i = analyse(c["id"], markets)
        tables += t
        infos.append(i)
    write(args.dir / "scout_calibration.csv", tables)
    write(args.dir / "scout_info.csv", infos)
    for i in infos:
        print(f"\n{i['candidate']}: {i['markets']} markets, {i['events']} events")
        for s in SNAPS + ("all",):
            print(f"  {s:6} n {i[s + '_n']:4} two-sided {i[s + '_two_sided']:4} tradable {i[s + '_tradable']:4} "
                  f"spread {i[s + '_spread']} brier {i[s + '_brier']}")
        for r in tables:
            if r["candidate"] == i["candidate"] and not r["group"].startswith("bucket") and (
                    r["snapshot"] == "all" or r["group"] == "tradable"):
                print(f"    {r['snapshot']:6}{r['group']:12} vs {r['versus']:3} n {r['n']:4} dates {r['dates']:3} "
                      f"price {100*r['avg_price']:5.1f} won {100*r['settled_yes']:5.1f} gap {100*r['gap']:+5.1f} "
                      f"[{100*r['ci_low']:+.1f}, {100*r['ci_high']:+.1f}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
