"""Rank the 20 scouting candidates. Run after series_report and scout_calibration.

The score was written AFTER the calibration results were seen, so treat the ranking as
organised judgement, not a test. It deliberately ignores the calibration gaps: none rests
on 10 or more settlement dates and also excludes zero.

  known      0-3  how much of the number is public before the close (scout_candidates)
  tradable   0-3  tradable quotes at the late + final snapshots, per event
                  (1.5+ = 3, 0.7+ = 2, 0.3+ = 1)
  pace       0-2  settlement dates in six months: 8+ = 2, 4+ = 1 (3 for recent monthlies)
  attention  0-1  median daily volume per series under 3,000 contracts
Ties go to the candidate with more settlement dates that had a late tradable quote.
Candidates with no open markets go last: they can't be traded or tested forward.
"""

from __future__ import annotations

import csv
import gzip
import json
import statistics
import sys
from pathlib import Path

from kalshi_weather.scout_calibration import is_tight, take, write
from kalshi_weather.scout_candidates import CANDIDATES
from kalshi_weather.series_scan import OUT


def points(x: float, steps: list[tuple[float, int]]) -> int:
    return next((p for lo, p in steps if x >= lo), 0)


def score(known: int, per_event: float, dates: int, median_gap: float, volume: float) -> int:
    monthly = dates >= 3 and median_gap <= 35
    return (known + points(per_event, [(1.5, 3), (0.7, 2), (0.3, 1)])
            + (2 if dates >= 8 else 1 if dates >= 4 or monthly else 0) + int(volume < 3000))


def main() -> int:
    with (OUT / "series_summary.csv").open(encoding="utf-8") as f:
        summary = {r["series"]: r for r in csv.DictReader(f)}
    rows = []
    for c in CANDIDATES:
        rs = [summary[s] for s in c["series"] if summary[s]["active_6m"] == "1"]
        with gzip.open(Path("data/scout") / f"{c['id']}.json.gz", "rt", encoding="utf-8") as f:
            markets = json.load(f)
        ok = [r for r in take(markets) if r["status"] == "ok"]
        late = [r for r in ok if r["snap"] != "early" and is_tight(r)]
        events = len({m["event_ticker"] for m in markets})
        dates = len({r["date"] for r in ok})
        gaps = [float(r["median_days_between_settlements"]) for r in rs if r["median_days_between_settlements"]]
        spreads = [float(r["spread_open"]) for r in rs if r["spread_open"]]
        vol = statistics.median(float(r["median_daily_volume"]) for r in rs)
        per = len(late) / events
        rows.append({"candidate": c["id"], "known": c["known"], "series": len(rs),
                     "settled_markets": sum(int(r["settled_markets"]) for r in rs),
                     "settled_events": sum(int(r["settled_events"]) for r in rs),
                     "median_daily_volume": round(vol),
                     "spread_open": round(statistics.median(spreads), 4) if spreads else "",
                     "open_markets": sum(int(r["open_markets"]) for r in rs), "sampled_dates": dates,
                     "late_tradable": len(late), "late_per_event": round(per, 2),
                     "late_dates": len({r["date"] for r in late}),
                     "score": score(c["known"], per, dates, statistics.median(gaps) if gaps else 999, vol)})
    rows.sort(key=lambda r: (r["open_markets"] == 0, -r["score"], -r["late_dates"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        print(" ".join(f"{k}={v}" for k, v in r.items()))
    write(Path("data/scout/scout_rank.csv"), rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
