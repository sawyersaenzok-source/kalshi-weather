"""POST HOC checks on Gate 0 for mention markets, chosen after seeing mention_analysis.py's results. Paper only.

1. Press briefings: is the NO profit spread over events, or a few briefings, void events or stale prices?
2. Is 2026-07-01 special, or do the late families shrink at any cut date?

    python -m kalshi_weather.mention_posthoc
"""

from __future__ import annotations

from collections import defaultdict

from kalshi_weather.mention_analysis import build, c, cw, earnings_rows, fade, line, load, pooled

LATE = ("sports", "news_tv", "entertainment")
CUTS = ("2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01", "2026-07-01")


def main() -> int:
    markets, ms, _ = load()
    rows, _ = build(markets, ms)
    good = [r for r in rows if r["ok"]]

    print("=== 1. press briefings, H-1 tradable, buying NO ===")
    pb = [r for r in good if r["family"] == "press_briefing" and r["snap"] == "H-1"]
    ev = defaultdict(list)
    for r in pb:
        ev[r["event"]].append(r)
    for e, rs in sorted(ev.items(), key=lambda x: x[1][0]["date"]):
        allw = [m for m in markets if m["event_ticker"] == e]
        vol = sum(float(m.get("volume_fp") or 0) for m in allw)
        print(f"  {rs[0]['date']} {e:28} n {len(rs):3} net {100*sum(r['net'] for r in rs)/len(rs):+6.1f}c  "
              f"YES {sum(r['win'] for r in rs):2}/{len(rs)}; whole event YES {sum(m['result']=='yes' for m in allw)}/{len(allw)} vol {vol:,.0f}")
    means = sorted((sum(r["net"] for r in rs) / len(rs), e) for e, rs in ev.items())
    print(f"  events with NO ahead: {sum(x > 0 for x, _ in means)}/{len(means)}")
    line("all", pb)
    line("without the 3 best events", [r for r in pb if r["event"] not in {e for _, e in means[-3:]}])
    line("events with at least one YES", [r for r in pb if any(x["win"] for x in ev[r["event"]])])
    line("spread 3c or less", [r for r in pb if r["ask"] - r["bid"] <= .03 + 1e-9])
    line("from 2026-04-01", [r for r in pb if r["date"] >= "2026-04-01"])
    print("\n=== 2. fade at placebo cuts, all quotes of each late family, cents ===")
    earn, _ = earnings_rows()
    by = {"earnings": earn, **{f: [r for r in good if r["family"] == f] for f in LATE}}
    for cut in CUTS:
        res = {f: fade(rs, cut) for f, rs in by.items()}
        print(f"  cut {cut}  " + " | ".join(f"{f} {c(x['F']) if 'F' in x else '-'}" for f, x in res.items()))
        use = [res[f] for f in LATE if "F" in res[f]]
        if use:
            print(f"      pooled late ({len(use)}): {cw(pooled(use))}")
    print("  before July only, cut 2026-04-01 (a fade that July cannot explain):")
    res = {f: fade([r for r in rs if r["date"] < "2026-07-01"], "2026-04-01") for f, rs in by.items()}
    print("      " + " | ".join(f"{f} {cw(x['F']) if 'F' in x else '-'}" for f, x in res.items()))
    print(f"      pooled late: {cw(pooled([res[f] for f in LATE if 'F' in res[f]]))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
