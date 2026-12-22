"""Check A for every family: since July 2026, do makers selling YES, or selling longshots, still make money?

Saved market data plus Kalshi's public trade history (read-only, public endpoints, never orders).
Earnings mentions already have this check (section 16, earnings_trades.py); this module only imports.

Settings fixed 2026-12-21, before any trade was downloaded (--freeze stores this file's hash first):

  Families   weather (24 city high-temperature series), gas (AAA series), tsa (KXTSAW, KXTSAD), census
             (the scouting sample minus TSA), mentions (the non-earnings word sample of section 19).
  Markets    settled yes/no, event date from 2026-07-01 to 2026-12-20. Event date: market date (weather,
             gas), close date (TSA), the event's end (census), Kalshi's milestone start (mentions; trump
             "before a date" contracts: close date; other mention events without a milestone are left out).
  Sample     whole events in a seeded random order (SEED), until a family has MAX_MARKETS markets.
  Fills      non-block trades from open until close (mentions with a milestone: until the start, as in
             section 16). A fill where the taker bought YES means a resting order sold YES at yes_price.
  Rules      YES-sellers: taker bought YES; maker P&L = yes_price - settled YES - maker fee.
             Longshot-sellers: the maker sold the side priced under 10c: taker bought YES at under 10c
             (P&L = yes_price - YES), or taker bought NO at under 10c, i.e. yes_price above 90c
             (P&L = YES - yes_price). Both minus the maker fee. Reported together and by side.
             Mirror, for direction only: NO-sellers (taker bought NO), all prices.
  Maker fee  each series' fee_type and fee_multiplier from GET /series at download time, plus any
             GET /series/fee_changes entry, applied by trade date. "quadratic" (and the combo-only
             type, for single markets): no maker fee. "quadratic_with_maker_fees":
             0.0175 * multiplier * P * (1 - P) per contract, rounded up to $0.0001 per fill.
  Measure    contract-weighted mean maker P&L per contract after the maker fee; 95% interval from 2,000
             resamples of clusters: date (weather, gas, TSA: one date's markets move together),
             candidate + date (census), event (mentions). "Still makes money" = interval above zero.
             Many cells are shown, so a lone cell above zero is a lead, not a result.
  Splits     family; 10c price buckets; series (20+ clusters); July-September vs October-December; fills
             more than 24 h before the end of the fill window.
  Depth      contracts and fills per market, contracts by price bucket, fill sizes (median, 90th, 99th
             percentile), for all fills and for longshot fills. Existing makers' fills, not what a newcomer
             at the back of the queue would get.
  Politeness one request at a time, at least 0.4 s apart, and none in the first 75 s after :00, :10, :15,
             :25, :30, :40, :45 or :55 (the live and Zillow loggers' run times). Trades come from the live
             endpoint for markets settled after Kalshi's historical cutoff, else the historical one.

    python -m kalshi_weather.maker_check --freeze
    python -m kalshi_weather.maker_check --download
    python -m kalshi_weather.maker_check
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import logging
import random
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

import requests

from kalshi_weather.history import KalshiClient, parse_ts

log = logging.getLogger("kalshi_weather.maker_check")
OUT = Path("data/maker_check")
FIRST, LAST = "2026-07-01", "2026-12-20"
MAX_MARKETS, SEED, BOOT = 1500, 20261222, 2000
MAKER_RATE, LONG, DAY = 0.0175, 0.10, 86400
FAMILIES = ("weather", "gas", "tsa", "census", "mentions")


# ------------------------------------------------------------------ markets

def _m(family, m, series, date, end):
    return {"family": family, "ticker": m["ticker"], "event": m["event_ticker"], "series": series, "date": date,
            "open": m["open_time"], "end": end, "settled": m["settlement_ts"], "win": int(m["result"] == "yes")}


def markets_for(family: str) -> list[dict]:
    """Settled markets in the window, one dict each: family, ticker, event, series, date, open, end, settled, win."""
    out = []
    if family == "weather":
        man = json.loads(Path("data/cities/manifest.json").read_text())
        for s, v in man.items():
            with open(v["markets_csv"].replace("\\", "/"), encoding="utf-8") as f:
                for m in csv.DictReader(f):
                    if m["result"] in ("yes", "no"):
                        out.append(_m(family, m, s, m["market_date"], m["close_time"]))
    elif family == "gas":
        from kalshi_weather import gas_calibration
        for m in gas_calibration.load(Path("data/gas/manifest.json"))[0]:
            if m["result"] in ("yes", "no"):
                out.append(_m(family, m, m["series"], m["market_date"], m["close_time"]))
    elif family == "tsa":
        from kalshi_weather import tsa_model
        for kind, ms in tsa_model.load_markets().items():
            for m in ms:
                if m["result"] in ("yes", "no"):
                    out.append(_m(family, m, "KXTSAW" if kind == "W" else "KXTSAD", m["close_time"][:10], m["close_time"]))
    elif family == "census":
        from kalshi_weather.scout_candidates import CANDIDATES
        for c in CANDIDATES:
            p = Path("data/scout") / f"{c['id']}.json.gz"
            if c["id"].startswith("tsa_") or not p.exists():
                continue
            with gzip.open(p, "rt", encoding="utf-8") as f:
                for m in json.load(f):
                    if m["result"] in ("yes", "no"):
                        d = datetime.fromtimestamp(m["event_end"], timezone.utc).date().isoformat()
                        x = _m(family, m, m["series"], d, m["close_time"])
                        x["cluster"] = f"{c['id']}|{d}"
                        out.append(x)
    elif family == "mentions":
        from kalshi_weather.mention_analysis import load
        from kalshi_weather.mention_history import family as mfam
        markets, ms, _ = load()
        for m in markets:
            if mfam(m["series"]) == "trump_window":
                out.append(_m(family, m, m["series"], m["close_time"][:10], m["close_time"]))
            elif m["event_ticker"] in ms:
                st = ms[m["event_ticker"]]["start_date"]
                out.append(_m(family, m, m["series"], parse_ts(st).date().isoformat(), st))
    out = [m for m in out if FIRST <= m["date"] <= LAST]
    for m in out:
        m.setdefault("cluster", m["event"] if family == "mentions" else f"{family}|{m['date']}")
    return out


def sample(markets: list[dict]) -> list[dict]:
    by = defaultdict(list)
    for m in markets:
        by[m["event"]].append(m)
    events = sorted(by)
    random.Random(SEED).shuffle(events)
    out = []
    for e in events:
        if len(out) >= MAX_MARKETS:
            break
        out += sorted(by[e], key=lambda m: m["ticker"])
    return out


# ------------------------------------------------------------------ fees

def ceil4(x: float) -> float:
    return float(Decimal(str(x)).quantize(Decimal("0.0001"), rounding=ROUND_CEILING))


def fee_schedule(series_meta: dict, changes: list[dict]):
    """series -> [(from_iso, fee_type, multiplier)] in date order."""
    sched = defaultdict(list)
    for c in changes:
        sched[c["series_ticker"]].append((c.get("scheduled_ts") or "", c.get("fee_type"), float(c.get("fee_multiplier") or 0)))
    out = {}
    for s, meta in series_meta.items():
        cur = (meta.get("fee_type"), float(meta.get("fee_multiplier") or 0))
        ch = sorted(sched.get(s, []))
        # the type before a change isn't recorded, so the current one is used until the first change
        out[s] = [("", *cur)] + ch
    return out


def maker_fee(sched, series: str, ts: str, price: float, n: float) -> float:
    rows = sched.get(series) or [("", "quadratic", 1.0)]
    kind, mult = rows[0][1], rows[0][2]
    for since, k, mu in rows[1:]:
        if since and ts >= since:
            kind, mult = k, mu
    if kind != "quadratic_with_maker_fees" or n <= 0:
        return 0.0
    return ceil4(MAKER_RATE * mult * price * (1 - price) * n) / n


# ------------------------------------------------------------------ download

class PoliteClient(KalshiClient):
    QUIET = (0, 10)  # minute % 15 values whose first 75 s are left to the loggers

    def get(self, path, params=None, retries: int = 6):
        while (wait := quiet_wait(datetime.now())) > 0:
            time.sleep(wait)
        return super().get(path, params, retries)


def quiet_wait(now: datetime) -> float:
    """Seconds left in a logger window (the first 75 s after minute % 15 == 0 or 10), else 0."""
    for q in PoliteClient.QUIET:
        el = ((now.minute % 15) - q) * 60 + now.second + now.microsecond / 1e6
        if 0 <= el < 75:
            return 75 - el
    return 0.0


def fetch_trades(client, ticker: str, historical: bool) -> list[list]:
    path = "/historical/trades" if historical else "/markets/trades"
    try:
        ts = list(client.paginate(path, {"ticker": ticker, "limit": 1000}, key="trades"))
    except requests.HTTPError as e:
        if e.response is None or e.response.status_code not in (400, 404):
            raise
        ts = []
    return [[t["created_time"], t["taker_side"], float(t.get("yes_price_dollars") or t.get("yes_price")),
             float(t.get("count_fp") or t.get("count")), bool(t.get("is_block_trade"))] for t in ts]


def download(out: Path = OUT, interval: float = 0.4) -> None:
    client = PoliteClient(min_interval=interval)
    out.mkdir(parents=True, exist_ok=True)
    picks = {f: sample(markets_for(f)) for f in FAMILIES}
    (out / "sample.json").write_text(json.dumps(picks), encoding="utf-8")
    series = sorted({m["series"] for v in picks.values() for m in v})
    meta = {}
    for s in series:
        try:
            meta[s] = client.get(f"/series/{s}")["series"]
        except requests.HTTPError:
            meta[s] = {}
    try:
        raw = client.get("/series/fee_changes", {"show_historical": "true"})
    except requests.HTTPError as e:
        raw = {"error": str(e)}
    changes = next((v for v in raw.values() if isinstance(v, list)), [])
    (out / "series.json").write_text(json.dumps({"series": meta, "fee_changes": changes, "fee_changes_raw": raw}),
                                     encoding="utf-8")
    cutoff = client.get("/historical/cutoff")["market_settled_ts"]
    for f, ms in picks.items():
        by = defaultdict(list)
        for m in ms:
            by[m["series"]].append(m)
        for i, (s, v) in enumerate(sorted(by.items()), 1):
            p = out / "trades" / f / f"{s}.json.gz"
            if p.exists():
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.time()
            data = {m["ticker"]: fetch_trades(client, m["ticker"], parse_ts(m["settled"]) < parse_ts(cutoff)) for m in v}
            tmp = p.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8") as fh:
                json.dump(data, fh)
            tmp.replace(p)
            log.info("%s [%d/%d] %s: %d markets, %d trades, %.0fs", f, i, len(by), s, len(v),
                     sum(len(x) for x in data.values()), time.time() - t0)


# ------------------------------------------------------------------ analysis

def fills(markets: list[dict], trades: dict, sched) -> list[dict]:
    out = []
    for m in markets:
        end = parse_ts(m["end"]).timestamp()
        for ts, taker, yp, n, block in trades.get(m["ticker"], []):
            t = parse_ts(ts).timestamp()
            if block or t >= end or n <= 0:
                continue
            sold = yp if taker == "yes" else 1 - yp            # price of the side the maker sold
            out.append({"family": m["family"], "series": m["series"], "cluster": m["cluster"], "date": m["date"],
                        "taker": taker, "yp": yp, "sold": sold, "n": n, "early": t < end - DAY,
                        "pnl": (yp - m["win"]) if taker == "yes" else (m["win"] - yp),
                        "fee": maker_fee(sched, m["series"], ts, yp, n), "ticker": m["ticker"]})
    return out


def wci(fs: list[dict], seed: int = SEED) -> dict:
    by = defaultdict(lambda: [0.0, 0.0])
    for f in fs:
        by[f["cluster"]][0] += f["n"] * (f["pnl"] - f["fee"])
        by[f["cluster"]][1] += f["n"]
    vals = list(by.values())
    if not vals:
        return {"contracts": 0}
    rng = random.Random(seed)
    sims = sorted(sum(v[0] for v in s) / sum(v[1] for v in s) for s in (rng.choices(vals, k=len(vals)) for _ in range(BOOT)))
    tot = sum(v[1] for v in vals)
    return {"contracts": round(tot), "clusters": len(vals), "mean": sum(v[0] for v in vals) / tot,
            "lo": sims[int(.025 * BOOT)], "hi": sims[int(.975 * BOOT) - 1],
            "fee": sum(f["fee"] * f["n"] for f in fs) / tot}


def depth(fs: list[dict]) -> dict:
    if not fs:
        return {}
    sizes = sorted(f["n"] for f in fs)
    q = lambda p: sizes[min(len(sizes) - 1, int(p * len(sizes)))]
    per = defaultdict(float)
    for f in fs:
        per[min(int(f["sold"] * 10), 9)] += f["n"]
    mk = {f["ticker"] for f in fs}
    return {"markets": len(mk), "fills": len(fs), "contracts": round(sum(sizes)), "per_market": round(sum(sizes) / len(mk)),
            "size_med": q(.5), "size_p90": q(.9), "size_p99": q(.99),
            "by_sold_price": {f"{10*b}-{10*b+10}c": round(v) for b, v in sorted(per.items())}}


def rules(fs: list[dict]) -> dict[str, list[dict]]:
    return {"YES-sellers": [f for f in fs if f["taker"] == "yes"],
            "longshot-sellers": [f for f in fs if f["sold"] < LONG],
            "  longshot YES sold": [f for f in fs if f["taker"] == "yes" and f["sold"] < LONG],
            "  longshot NO sold": [f for f in fs if f["taker"] == "no" and f["sold"] < LONG],
            "mirror: NO-sellers": [f for f in fs if f["taker"] == "no"]}


def line(label, r) -> str:
    if not r.get("contracts"):
        return f"  {label:40} none"
    return (f"  {label:40} contracts {r['contracts']:>10,} clusters {r['clusters']:4}  "
            f"{100*r['mean']:+6.2f}c [{100*r['lo']:+6.2f}, {100*r['hi']:+6.2f}]  fee {100*r['fee']:.2f}c")


def digest() -> str:
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--freeze", action="store_true")
    ap.add_argument("--download", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    frozen = OUT / "settings_frozen.json"
    if args.freeze:
        if frozen.exists():
            print("already frozen:", frozen.read_text())
            return 1
        OUT.mkdir(parents=True, exist_ok=True)
        frozen.write_text(json.dumps({"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                      "sha256": digest()}, indent=1))
        print(frozen.read_text())
        return 0
    if not frozen.exists() or json.loads(frozen.read_text())["sha256"] != digest():
        print("NOTE: maker_check.py differs from the frozen settings")
    if args.download:
        download()
        return 0
    picks = json.loads((OUT / "sample.json").read_text(encoding="utf-8"))
    sj = json.loads((OUT / "series.json").read_text(encoding="utf-8"))
    sched = fee_schedule(sj["series"], sj["fee_changes"])
    kinds = defaultdict(set)
    for s, meta in sj["series"].items():
        kinds[(meta.get("fee_type"), meta.get("fee_multiplier"))].add(s)
    print("fee types:", {f"{k[0]} x{k[1]}": len(v) for k, v in kinds.items()}, "| fee changes:", len(sj["fee_changes"]))
    table = []
    for fam in FAMILIES:
        trades = {}
        for p in sorted((OUT / "trades" / fam).glob("*.json.gz")):
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                trades.update(json.load(fh))
        ms = [m for m in picks[fam] if m["ticker"] in trades]
        fs = fills(ms, trades, sched)
        print(f"\n=== {fam}: {len(ms)} markets in {len({m['event'] for m in ms})} events, {len(fs):,} fills ===")
        for name, g in rules(fs).items():
            r = wci(g)
            table.append({"family": fam, "rule": name.strip(), "group": "all", **{k: v for k, v in r.items()}})
            print(line(name, r))
            if name.startswith("  ") or name.startswith("mirror"):
                continue
            for label, sub in ((f"{name}, Jul-Sep", [f for f in g if f["date"] < "2026-10-01"]),
                               (f"{name}, Oct-Dec", [f for f in g if f["date"] >= "2026-10-01"]),
                               (f"{name}, >24 h before the end", [f for f in g if f["early"]])):
                r = wci(sub)
                table.append({"family": fam, "rule": name, "group": label.split(", ", 1)[1], **r})
                print(line("    " + label.split(", ", 1)[1], r))
            for b in range(10):
                sub = [f for f in g if min(int(f["sold"] * 10), 9) == b] if name == "YES-sellers" else []
                if sub:
                    r = wci(sub)
                    table.append({"family": fam, "rule": name, "group": f"sold at {10*b}-{10*b+10}c", **r})
                    print(line(f"    sold at {10*b}-{10*b+10}c", r))
            ser = defaultdict(list)
            for f in g:
                ser[f["series"]].append(f)
            for s, sub in sorted(ser.items()):
                r = wci(sub)
                if r["clusters"] >= 20:
                    table.append({"family": fam, "rule": name, "group": f"series {s}", **r})
                    print(line(f"    {s}", r))
        print("  depth, all fills:", json.dumps(depth(fs)))
        print("  depth, longshot fills:", json.dumps(depth(rules(fs)["longshot-sellers"])))
    with (OUT / "maker_check.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=sorted({k for t in table for k in t}))
        w.writeheader()
        w.writerows(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
