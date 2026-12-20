"""TSA passenger model scored against Kalshi's weekly (KXTSAW) and daily (KXTSAD) markets.

PAPER ANALYSIS ONLY: public market data and TSA's public page; places nothing.

All rules below were fixed before any price was compared with a result. `--lock`
records this file's SHA-256; scoring refuses to run if the file changed since.

Information at a snapshot
  TSA posts counts Monday to Friday "by 9 a.m.". The count for day d is treated as
  known from 12:00 ET on the first non-holiday weekday after d (3 hours of slack),
  and never before Kalshi first settled a market that needed it.

Forecast of day t (no fitted parameters)
  LY(t) = count on the matching day last year: 364 days earlier (same weekday), or the
  same position around a holiday (HOLIDAYS below). A non-holiday day never uses a
  holiday-window day as its match; it steps back a week instead.
  A = latest known same-weekday count * LY(t) / LY(that day)      "last week"
  B = LY(t) * median of count / LY over the last 14 known days    "last year"
  PRIMARY = sqrt(A * B). A and B alone are reported for information.
  Weekly average = mean of known counts and forecasts for Monday to Sunday.

Probability
  Replay the same forecast, at the same snapshot, for past weeks (days) whose result
  was known by then. Gaussian kernel (Silverman) on those log errors. Weeks (days)
  touching a holiday window use only past holiday errors; others only normal ones.
  Weekly: last 52, at least 12. Daily: last 60, at least 20.

Snapshots: weekly 13:00 and 21:00 ET, Monday to Sunday. Daily 13:00, 17:00, 21:00 ET
  on the day and 06:00 ET the next morning. Only markets open at the snapshot.
Test window: weeks ending 2024-01-07 onward; all daily markets.

Known limitation: TSA has revised some older counts (usually by under 0.1%, at times by
  0.5% or more), and the model sees today's version. Results always come from Kalshi.

Scoring (same as gas_model): mid = (bid + ask) / 2, no bid = 0, no ask = 1. MAIN SET =
  spread of 10c or less. Brier and log loss averaged within each event-snapshot, then
  over event-snapshots. 95% intervals resample calendar weeks.
Gate, separately for weekly and daily: a trading backtest runs only if PRIMARY has both
  lower Brier and lower log loss than the market on the main set, all snapshots pooled.

    python -m kalshi_weather.tsa_model --download   # counts, markets, candles
    python -m kalshi_weather.tsa_model --check      # 2023 forecast error; no prices
    python -m kalshi_weather.tsa_model --lock
    python -m kalshi_weather.tsa_model
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import random
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from kalshi_weather.calibration import price_at
from kalshi_weather.forecast_model import phi
from kalshi_weather.history import KalshiClient, market_date, parse_ts

ET = ZoneInfo("America/New_York")
DIR = Path("data/tsa")
URL = "https://www.tsa.gov/travel/passenger-volumes"
UA = "kalshi-weather-paper-bot/0.1 (research; read-only)"
TEST_START = date(2024, 1, 1)
EPS = 0.001
MAX_SPREAD = 0.10
BOOT = 10000
MODELS = ("primary", "last_week", "last_year")
W_SNAPS = [(i, h) for i in range(7) for h in (13, 21)]
D_SNAPS = [(0, 13), (0, 17), (0, 21), (1, 6)]
D = timedelta(days=1)


# --------------------------------------------------------------- calendar

def nth(year, month, weekday, n):
    d = date(year, month, 1)
    d += D * ((weekday - d.weekday()) % 7)
    return d + D * 7 * (n - 1)


def last_monday_may(y):
    d = date(y, 5, 31)
    return d - D * d.weekday()


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    q = h + l - 7 * m + 114
    return date(y, q // 31, q % 31 + 1)


# name -> (date in year y, first day, last day of the window relative to it)
HOLIDAYS = {
    "mlk": (lambda y: nth(y, 1, 0, 3), -3, 1),
    "presidents": (lambda y: nth(y, 2, 0, 3), -3, 1),
    "easter": (easter, -4, 2),
    "memorial": (last_monday_may, -4, 2),
    "july4": (lambda y: date(y, 7, 4), -4, 4),
    "labor": (lambda y: nth(y, 9, 0, 1), -4, 2),
    "columbus": (lambda y: nth(y, 10, 0, 2), -4, 2),
    "thanksgiving": (lambda y: nth(y, 11, 3, 4), -6, 5),
    "christmas": (lambda y: date(y, 12, 25), -6, 11),
}


@lru_cache(None)
def holiday(d: date):
    for name, (f, a, b) in HOLIDAYS.items():
        for y in (d.year, d.year - 1):
            off = (d - f(y)).days
            if a <= off <= b:
                return name, y, off
    return None


@lru_cache(None)
def match(d: date) -> date:
    """The day last year that d is compared with."""
    h = holiday(d)
    if h:
        name, y, off = h
        return HOLIDAYS[name][0](y - 1) + D * off
    m = d - D * 364
    while holiday(m):
        m -= D * 7
    return m


@lru_cache(None)
def federal(y):
    fixed = []
    for mo, da in ((1, 1), (6, 19), (7, 4), (11, 11), (12, 25)):
        d = date(y, mo, da)
        fixed.append(d - D if d.weekday() == 5 else d + D if d.weekday() == 6 else d)
    return set(fixed) | {nth(y, 1, 0, 3), nth(y, 2, 0, 3), last_monday_may(y), nth(y, 9, 0, 1),
                         nth(y, 10, 0, 2), nth(y, 11, 3, 4)}


def et(d: date, hour: int) -> float:
    return datetime.combine(d, dtime(hour), ET).timestamp()


@lru_cache(None)
def rule_known(d: date) -> float:
    p = d + D
    while p.weekday() >= 5 or p in federal(p.year):
        p += D
    return et(p, 12)


# ------------------------------------------------------------------ model

class Model:
    def __init__(self, counts: dict[date, int], settled: dict[date, float] | None = None):
        """settled[d]: when Kalshi first settled a market needing day d's count."""
        self.y = counts
        self.known_at = {d: max(rule_known(d), (settled or {}).get(d, 0)) for d in counts}
        self.cache: dict = {}

    def ly(self, d):
        return self.y.get(match(d))

    def growth(self, d, at):
        """Median count / last year over the last 14 days known at `at`, looking back from d."""
        r, s = [], d - D
        while len(r) < 14 and s > d - D * 45:
            if s in self.y and self.known_at[s] <= at and self.ly(s):
                r.append(self.y[s] / self.ly(s))
            s -= D
        return statistics.median(r) if len(r) == 14 else None

    def day(self, d, at, start):
        """{model: forecast} for day d; `start` anchors the growth lookback."""
        base, g = self.ly(d), self.growth(start, at)
        s = d - D * 7
        while s > d - D * 35 and not (s in self.y and self.known_at[s] <= at and self.ly(s)):
            s -= D * 7
        if not base or g is None or s not in self.y or self.known_at[s] > at or not self.ly(s):
            return None
        a, b = self.y[s] * base / self.ly(s), base * g
        return {"primary": math.sqrt(a * b), "last_week": a, "last_year": b}

    def forecast(self, kind, d, snap):
        """Weekly (d = Sunday) average or daily count, as seen at the snapshot."""
        key = (kind, d, snap)
        if key not in self.cache:
            self.cache[key] = self._forecast(kind, d, snap)
        return self.cache[key]

    def _forecast(self, kind, d, snap):
        days = [d - D * i for i in range(6, -1, -1)] if kind == "W" else [d]
        at = et(days[0] + D * snap[0], snap[1])
        tot = dict.fromkeys(MODELS, 0.0)
        for x in days:
            if x in self.y and self.known_at[x] <= at:
                f = dict.fromkeys(MODELS, self.y[x])
            else:
                f = self.day(x, at, days[-1] + D)
            if f is None:
                return None
            for m in MODELS:
                tot[m] += f[m] / len(days)
        return tot

    def actual(self, kind, d):
        days = [d - D * i for i in range(7)] if kind == "W" else [d]
        return sum(self.y[x] for x in days) / len(days) if all(x in self.y for x in days) else None

    def is_holiday(self, kind, d):
        return any(holiday(d - D * i) for i in range(7 if kind == "W" else 1))

    def errors(self, kind, d, snap, model):
        step, want, need = (7, 52, 12) if kind == "W" else (1, 60, 20)
        at = et(d - D * 6 + D * snap[0] if kind == "W" else d + D * snap[0], snap[1])
        hol, out, s = self.is_holiday(kind, d), [], d - D * step
        while len(out) < want and s >= date(2023, 1, 1):
            if self.is_holiday(kind, s) == hol and s in self.y and self.known_at[s] <= at:
                f, a = self.forecast(kind, s, snap), self.actual(kind, s)
                if f and a:
                    out.append(math.log(a / f[model]))
            s -= D * step
        return out if len(out) >= need else None


def prob_above(x: float, f: float, errs: list[float]) -> float:
    n = len(errs)
    h = max(1.06 * statistics.stdev(errs) * n ** -0.2, 1e-4)
    z = math.log(f / x)
    return sum(phi((z + e) / h) for e in errs) / n


# --------------------------------------------------------------- download

def parse_counts(html: str) -> dict[date, int]:
    rows = re.findall(r"<td[^>]*>\s*(\d{1,2}/\d{1,2}/\d{4})\s*</td>\s*<td[^>]*>\s*([\d,]+)", html)
    return {datetime.strptime(d, "%m/%d/%Y").date(): int(n.replace(",", "")) for d, n in rows}


def download():
    DIR.mkdir(parents=True, exist_ok=True)
    counts = {}
    for y in ("", "/2025", "/2024", "/2023", "/2022", "/2021"):
        r = requests.get(URL + y, headers={"User-Agent": UA}, timeout=60)
        r.raise_for_status()
        got = parse_counts(r.text)
        print(f"TSA{y or ' current'}: {len(got)} days")
        counts.update(got)
        time.sleep(2)
    with (DIR / "counts.csv").open("w", newline="") as f:
        csv.writer(f).writerows([["date", "passengers"], *sorted((d.isoformat(), n) for d, n in counts.items())])
    from kalshi_weather.history import fetch_candles
    client = KalshiClient()
    cut = parse_ts(client.get("/historical/cutoff")["market_settled_ts"])
    for s in ("KXTSAW", "KXTSAD"):
        seen = {m["ticker"]: m for m in client.paginate("/historical/markets", {"series_ticker": s, "limit": 1000})}
        seen.update({m["ticker"]: m for m in client.paginate(
            "/markets", {"series_ticker": s, "status": "settled", "limit": 1000})})
        out = []
        for m in seen.values():
            d = market_date(m["event_ticker"])
            if m.get("result") not in ("yes", "no") or d is None or d < TEST_START:
                continue
            ep = "live" if parse_ts(m["settlement_ts"]) >= cut else "historical"
            cs = fetch_candles(client, s, m, ep)
            def px(c, side):
                q = c.get(side) or {}
                return q.get("close_dollars", q.get("close"))
            out.append({**{k: m.get(k) for k in ("ticker", "event_ticker", "open_time", "close_time",
                        "settlement_ts", "result", "expiration_value", "strike_type", "floor_strike",
                        "cap_strike", "rules_primary", "volume_fp")},
                        "candles": [[int(c["end_period_ts"]), px(c, "yes_bid"), px(c, "yes_ask")] for c in cs]})
        with gzip.open(DIR / f"{s}.json.gz", "wt", encoding="utf-8") as f:
            json.dump(out, f)
        print(s, len(out), "markets")


def load_counts():
    with (DIR / "counts.csv").open() as f:
        return {date.fromisoformat(r["date"]): int(r["passengers"]) for r in csv.DictReader(f)}


def load_markets():
    out = {}
    for k, s in (("W", "KXTSAW"), ("D", "KXTSAD")):
        with gzip.open(DIR / f"{s}.json.gz", "rt", encoding="utf-8") as f:
            out[k] = json.load(f)
    return out


def settled_times(markets) -> dict[date, float]:
    first: dict[date, float] = {}
    for kind, ms in markets.items():
        ev = defaultdict(list)
        for m in ms:
            # A market that closed early on an obvious outcome says nothing about publication.
            ev[market_date(m["event_ticker"])].append(parse_ts(m["settlement_ts"]).timestamp())
        for d, ts in ev.items():
            t = min(x for x in ts if x >= et(d + D, 0)) if any(x >= et(d + D, 0) for x in ts) else 0
            first[d] = min(first.get(d, math.inf), t) if kind == "D" and d in first else t
    return first


# ---------------------------------------------------------------- scoring

def strike(m) -> float:
    """Three early-2025 weekly markets have no floor_strike; their ticker says -A2.05."""
    x = float(m["floor_strike"] or re.search(r"-A([\d.]+)$", m["ticker"]).group(1))
    return x * 1e6 if x < 100 else x


def quotes(kind, ms):
    """(event date, snapshot) -> contracts with a two-sided view at the snapshot."""
    out = defaultdict(list)
    for m in ms:
        d = market_date(m["event_ticker"])
        x = strike(m)
        o, c = parse_ts(m["open_time"]).timestamp(), parse_ts(m["close_time"]).timestamp()
        asks = [(t, a) for t, b, a in m["candles"] if a not in (None, "")]
        bids = [(t, b) for t, b, a in m["candles"] if b not in (None, "")]
        first = d - D * 6 if kind == "W" else d
        for snap in (W_SNAPS if kind == "W" else D_SNAPS):
            at = et(first + D * snap[0], snap[1])
            if not o < at < c:
                continue
            when = datetime.fromtimestamp(at, timezone.utc)
            a, b = price_at(asks, when), price_at(bids, when)
            ask, bid = min(float(a[1]), 1.0) if a else 1.0, float(b[1]) if b else 0.0
            if ask >= 1 and bid <= 0:
                continue
            out[d, snap].append({"ticker": m["ticker"], "x": x, "bid": bid, "ask": ask, "mid": (bid + ask) / 2,
                                 "y": int(m["result"] == "yes"), "main": round(ask - bid, 6) <= MAX_SPREAD})
    return out


def brier(p, y):
    return (p - y) ** 2


def logloss(p, y):
    p = min(max(p, EPS), 1 - EPS)
    return -math.log(p if y else 1 - p)


def ci(groups, seed=11):
    """Ratio of sums over resampled groups of (sum, count)."""
    rng, sims = random.Random(seed), []
    for _ in range(BOOT):
        p = rng.choices(groups, k=len(groups))
        sims.append(sum(a for a, _ in p) / sum(n for _, n in p))
    sims.sort()
    return sims[int(.025 * BOOT)], sims[int(.975 * BOOT) - 1]


def compare(rows, model, keep=lambda r: True, main_only=True):
    cells = defaultdict(list)
    for r in rows:
        if (r["main"] or not main_only) and keep(r):
            cells[r["date"], r["snap"]].append(r)
    if not cells:
        return None
    res = {"contracts": sum(map(len, cells.values())), "cells": len(cells)}
    for name, f in (("brier", brier), ("logloss", logloss)):
        by = defaultdict(lambda: [0.0, 0])
        mk = 0.0
        for (d, _), rs in cells.items():
            m0 = sum(f(r["mid"], r["y"]) for r in rs) / len(rs)
            m1 = sum(f(r[model], r["y"]) for r in rs) / len(rs)
            mk += m0
            g = by[d + D * (6 - d.weekday())]
            g[0] += m1 - m0
            g[1] += 1
        diff = sum(g[0] for g in by.values()) / len(cells)
        lo, hi = ci([tuple(g) for g in by.values()])
        res |= {name + "_mkt": mk / len(cells), name + "_diff": diff, name + "_lo": lo, name + "_hi": hi}
        res["weeks"] = len(by)
    return res


def score(kind, ms, model: Model):
    rows, skipped = [], 0
    for (d, snap), cs in sorted(quotes(kind, ms).items()):
        f = model.forecast(kind, d, snap)
        errs = {m: model.errors(kind, d, snap, m) for m in MODELS}
        if not f or not all(errs.values()):
            skipped += 1
            continue
        for c in cs:
            rows.append({"kind": kind, "date": d, "snap": snap, "holiday": model.is_holiday(kind, d), **c,
                         **{m: prob_above(c["x"], f[m], errs[m]) for m in MODELS}})
    return rows, skipped


def sha():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def show(label, c):
    if c is None:
        return print(f"{label:34s} none")
    print(f"{label:34s} {c['contracts']:5d} {c['cells']:5d} {c['weeks']:4d}  "
          f"{c['brier_mkt']:.4f} {c['brier_diff']:+.4f} [{c['brier_lo']:+.4f},{c['brier_hi']:+.4f}]  "
          f"{c['logloss_mkt']:.4f} {c['logloss_diff']:+.4f} [{c['logloss_lo']:+.4f},{c['logloss_hi']:+.4f}]")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for a in ("download", "check", "lock"):
        p.add_argument("--" + a, action="store_true")
    a = p.parse_args(argv)
    if a.download:
        download()
        return 0
    lock = DIR / "lock.json"
    if a.lock:
        if lock.exists():
            sys.exit(f"already locked: {lock.read_text()}")
        lock.write_text(json.dumps({"locked_at_utc": datetime.now(timezone.utc).isoformat(), "sha256": sha()}))
        print(lock.read_text())
        return 0
    counts = load_counts()
    if a.check:
        m = Model({d: n for d, n in counts.items() if d < TEST_START})
        for kind, snaps, start, step in (("W", W_SNAPS, date(2023, 1, 8), 7), ("D", D_SNAPS, date(2023, 1, 1), 1)):
            for snap in snaps:
                e = {k: [] for k in MODELS}
                d = start
                while d < TEST_START:
                    f, act = m.forecast(kind, d, snap), m.actual(kind, d)
                    if f and act:
                        for k in MODELS:
                            e[k].append(abs(math.log(act / f[k])))
                    d += D * step
                print(kind, snap, len(e["primary"]), {k: f"{100 * statistics.mean(v):.2f}%" for k, v in e.items()})
        return 0
    if not lock.exists() or json.loads(lock.read_text())["sha256"] != sha():
        sys.exit("model file is not locked, or changed since it was locked")
    markets = load_markets()
    model = Model(counts, settled_times(markets))
    print(f"{'set':34s} contr cells weeks  Brier mkt, model-mkt [95% CI]        log loss mkt, model-mkt [95% CI]")
    allrows = []
    for kind, name in (("W", "weekly"), ("D", "daily")):
        rows, skipped = score(kind, markets[kind], model)
        allrows += rows
        print(f"-- {name}: {len(rows)} quoted contract-snapshots, {skipped} event-snapshots skipped")
        for m in MODELS:
            show(f"{name} {m} MAIN", compare(rows, m))
        show(f"{name} primary all quoted", compare(rows, "primary", main_only=False))
        for s in (W_SNAPS if kind == "W" else D_SNAPS):
            show(f"{name} primary {s}", compare(rows, "primary", lambda r: r["snap"] == s))
        for h in (False, True):
            show(f"{name} primary holiday={h}", compare(rows, "primary", lambda r: r["holiday"] == h))
        c = compare(rows, "primary")
        print(f"GATE {name}: {'PASS' if c and c['brier_diff'] < 0 and c['logloss_diff'] < 0 else 'FAIL'}")
    with (DIR / "scored.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(allrows[0]))
        w.writeheader()
        w.writerows(allrows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
