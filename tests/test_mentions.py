"""Non-earnings mention markets: synthetic data only, no network."""

from datetime import date, datetime, timezone

import pytest

from kalshi_weather import mention_analysis as A
from kalshi_weather import mention_history as H

START = datetime(2026, 5, 1, 18, tzinfo=timezone.utc)
T = int(START.timestamp())


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def market(tk="KXFEDMENTION-X-A", series="KXFEDMENTION", result="no", open_h=-48, close_h=3, candles=None, **kw):
    return {"ticker": tk, "event_ticker": tk.rsplit("-", 1)[0], "series": series, "result": result,
            "open_time": iso(T + open_h * 3600), "close_time": iso(T + close_h * 3600), "title": "What will X say?",
            "rules_primary": "If X says A as part of Y, then the market resolves to Yes.",
            "custom_strike": {"Word": "A"}, "candles": candles or [], **kw}


MS = {"KXFEDMENTION-X": {"start_date": iso(T)}}
CANDLES = [[T - 86400, "0.40", "0.44", None, "1"], [T - 3600, "0.50", "0.54", None, "5"],
           [T, "0.80", "0.84", None, "7"], [T + 3600, "0.98", "0.99", None, "100"]]


def test_series_filter_keeps_earnings_out():
    s = {"ticker": "KXFEDMENTION", "category": "Mentions"}
    assert H.is_mention_series(s)
    assert not H.is_mention_series({"ticker": "KXEARNINGSMENTIONMETA", "category": "Mentions"})
    assert H.is_mention_series({"ticker": "KXVANCEINGRAHAM", "category": "Politics"})
    assert not H.is_mention_series({"ticker": "KXHIGHNY", "category": "Climate and Weather"})


def test_families():
    assert H.family("KXTRUMPSAYMONTH") == "trump_window"
    assert H.family("KXTRUMPMENTIONB") == H.family("KXDJTCPAC") == "trump_events"
    assert H.family("KXNBAMENTION") == "sports"
    assert H.family("KXVANCEMENTION") == "politicians"
    listed = [s for v in H.FAMILIES.values() for s in v.split()]
    assert len(listed) == len(set(listed))


def test_sample_rules():
    ok = [market(f"KXNBAMENTION-X-{i}", "KXNBAMENTION") for i in range(9)]
    a, b = (H.sample("KXNBAMENTION", "NEWMENTION.pdf", x, {}) for x in (ok, ok[::-1]))
    assert len(a) == 4 and a == b  # capped, and doesn't depend on input order
    assert H.sample("KXFEDMENTION", "MENTIONCOMBO.pdf", ok, {}) == []
    late = market(open_h=0)
    assert H.sample("KXFEDMENTION", "", [late], MS) == []
    assert H.sample("KXFEDMENTION", "", [market(title="X Earnings Call")], MS) == []
    assert H.sample("KXFEDMENTION", "", [market(custom_strike={"Word": "Event does not occur"})], MS) == []


def test_deadline_is_midnight_et():
    r = "If A is stated by Donald Trump after Nov 9, 2026 at 8:30am ET and before Nov 16, 2026 at 12:00am ET, then"
    assert A.deadline(r) == datetime(2026, 11, 16, 5, tzinfo=timezone.utc).timestamp()
    assert A.deadline("before Jul 1, 2025, then") == datetime(2025, 7, 1, 4, tzinfo=timezone.utc).timestamp()
    assert A.deadline("no date") is None


def test_build_uses_only_prices_before_the_snapshot():
    rows, _ = A.build([market(candles=CANDLES)], MS)
    got = {r["snap"]: (r["bid"], r["ask"]) for r in rows}
    assert got == {"D-1": (.40, .44), "H-1": (.50, .54)}
    h = next(r for r in rows if r["snap"] == "H-1")
    assert h["ok"] and h["net"] == pytest.approx(.50 - 0 - .0175)


def test_build_drops_bad_start_and_closed_markets():
    early = [[T - 20 * 3600, "0.4", "0.5", None, "900"], *CANDLES]
    assert A.build([market(candles=early)], MS)[0] == []
    rows, _ = A.build([market(candles=CANDLES, close_h=-2)], MS)
    assert [r["snap"] for r in rows] == ["D-1"]


def test_estimated_start_never_gives_h1():
    rows, info = A.build([market(candles=CANDLES)], {})
    assert {r["snap"] for r in rows} == {"D-1"} and rows[0]["est"]
    assert rows[0]["bid"] == .40


def test_launch_takes_the_main_run():
    d = [date(2025, 2, 1), date(2025, 9, 1), date(2025, 9, 20), date(2025, 10, 30)]
    assert A.launch(d) == date(2025, 9, 1)


def rows_for_fade(before, after, n=40):
    out = []
    for i in range(n):
        for d, p in ((date(2026, 1, 1 + i % 28), before), (date(2026, 8, 1 + i % 28), after)):
            win = int(i % 10 < p * 10)
            out.append({"family": "f", "date": d.isoformat(), "cluster": f"{d}{i}", "w": 1.0, "y": .5 - win})
    return out


def test_fade_and_verdicts():
    f = A.fade(rows_for_fade(.1, .5))
    assert f["F"][0] == pytest.approx(.4) and A.fade_verdict(f) == "faded"
    assert A.fade_verdict(A.fade(rows_for_fade(.5, .5))) == "nothing to fade"
    assert A.fade_verdict(A.fade(rows_for_fade(.1, .5, n=5))) == "can't be tested"
    assert A.pooled([f, f])[0] == pytest.approx(.4)
