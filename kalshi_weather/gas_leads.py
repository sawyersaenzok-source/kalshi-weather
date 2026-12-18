"""Forward test of the two gas leads from FINDINGS.md section 7. PAPER ONLY.

RULES LOCKED 2026-12-18. Do not edit the constants below; a changed rule is a
new test that needs new data. Only markets with a settlement date from
2026-12-19 on count, so nothing used to find the leads can be scored here.

  daily_2200    KXAAAGASD at 22:00 ET on D-1: buy 1 NO at 1 - yes_bid on every
                contract with a bid and an ask whose midpoint is in [10c, 30c).
  weekly_thu    KXAAAGASW at 12:00 ET on D-4 (Thursday): buy 1 NO at
                1 - yes_bid on every contract with midpoint in [10c, 90c) and a
                spread of 5c or less.

Quotes: last hourly candle ending at/before the snapshot, at most 2 hours old.
Hold to settlement. Kalshi taker fee on one contract, $0.0001 rounding (the
whole-cent rule is reported too, but doesn't decide).

Measure: mean net P&L per contract. One look only: results stay hidden until a
lead has its planned number of settlement dates with at least one trade, and
only those first dates count (daily 90, weekly 26). A lead PASSES if the lower
end of its 97.5% interval (whole dates resampled; 97.5% rather than 95% because
there are two leads) is above zero. Otherwise it FAILS.

    python -m kalshi_weather.gas_leads --download   # fetch settled markets, then report
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from kalshi_weather.backtest_no import taker_fee
from kalshi_weather.gas_calibration import load, take_snapshots
from kalshi_weather.gas_history import GAS_MARKET_COLUMNS, gas_market_row
from kalshi_weather.history import KalshiClient, run

FIRST_DATE = "2026-12-19"
LEADS = {
    "daily_2200": {"series": "KXAAAGASD", "snapshot": "D-1 22:00 ET", "mid": (Decimal("0.10"), Decimal("0.30")),
                   "max_spread": None, "target_dates": 90},
    "weekly_thu": {"series": "KXAAAGASW", "snapshot": "D-4 12:00 ET", "mid": (Decimal("0.10"), Decimal("0.90")),
                   "max_spread": Decimal("0.05"), "target_dates": 26},
}
ALPHA = 0.025
BOOT = 10000
SEED = 20261218


def trades_for(lead: dict, markets, asks, bids) -> list[dict]:
    out = []
    eligible = [m for m in markets if m["series"] == lead["series"] and m["market_date"] >= FIRST_DATE]
    for r, status in take_snapshots(eligible, asks, bids):
        if status != "ok" or r["snapshot"] != lead["snapshot"]:
            continue
        bid, ask = Decimal(r["yes_bid"] or "0"), Decimal(r["yes_ask"])
        mid = (bid + ask) / 2
        if bid <= 0 or not lead["mid"][0] <= mid < lead["mid"][1]:
            continue
        if lead["max_spread"] is not None and ask - bid > lead["max_spread"]:
            continue
        price = 1 - bid
        gross = (1 if r["result"] == "no" else 0) - price
        out.append({"market_date": r["market_date"], "ticker": r["ticker"], "price": price,
                    "won": r["result"] == "no", "pnl": gross - taker_fee(price, 1, "centicent"),
                    "pnl_cent": gross - taker_fee(price, 1, "cent")})
    return out


def evaluate(lead: dict, trades: list[dict]) -> dict:
    by = defaultdict(list)
    for t in trades:
        by[t["market_date"]].append(t)
    used = sorted(by)[: lead["target_dates"]]
    if len(used) < lead["target_dates"]:
        return {"status": "WAITING", "dates": len(used), "target": lead["target_dates"]}
    groups = [(len(by[d]), float(sum(t["pnl"] for t in by[d]))) for d in used]
    rng, means = random.Random(SEED), []
    for _ in range(BOOT):
        s = rng.choices(groups, k=len(groups))
        means.append(sum(p for _, p in s) / sum(n for n, _ in s))
    means.sort()
    lo, hi = means[int(ALPHA / 2 * BOOT)], means[int((1 - ALPHA / 2) * BOOT) - 1]
    ts = [t for d in used for t in by[d]]
    return {"status": "PASS" if lo > 0 else "FAIL", "dates": len(used), "target": lead["target_dates"],
            "trades": len(ts), "won": sum(t["won"] for t in ts), "through": used[-1],
            "mean_pnl": float(sum(t["pnl"] for t in ts)) / len(ts), "ci": (lo, hi),
            "mean_pnl_cent": float(sum(t["pnl_cent"] for t in ts)) / len(ts)}


def download(out: Path) -> None:
    """Fresh copy of everything settled since the lock date; replaces the previous manifest."""
    days = (datetime.now(timezone.utc).date() - date.fromisoformat(FIRST_DATE)).days + 2
    client, man = KalshiClient(min_interval=0.25), {}
    for s in sorted({x["series"] for x in LEADS.values()}):
        res = run(max(days, 1), out, s, client, row_fn=gas_market_row, columns=GAS_MARKET_COLUMNS)
        man[s] = {"markets_csv": str(res["markets_csv"]), "candles_csv": str(res["candles_csv"])}
    (out / "manifest.json").write_text(json.dumps(man, indent=1))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--dir", type=Path, default=Path("data/gas/forward"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.download:
        args.dir.mkdir(parents=True, exist_ok=True)
        download(args.dir)
    if not (args.dir / "manifest.json").exists():
        print("No forward data yet; run with --download.")
        return 0
    markets, asks, bids = load(args.dir / "manifest.json")
    for name, lead in LEADS.items():
        r = evaluate(lead, trades_for(lead, markets, asks, bids))
        if r["status"] == "WAITING":
            print(f"{name}: WAITING, {r['dates']} of {r['target']} settlement dates. Results hidden until then.")
        else:
            print(f"{name}: {r['status']}. {r['trades']} trades on {r['dates']} dates through {r['through']}, "
                  f"{r['won']} won; mean net P&L {100 * r['mean_pnl']:+.2f}c per contract "
                  f"[97.5% CI {100 * r['ci'][0]:+.2f}, {100 * r['ci'][1]:+.2f}]; "
                  f"whole-cent fees {100 * r['mean_pnl_cent']:+.2f}c")
    return 0


if __name__ == "__main__":
    sys.exit(main())
