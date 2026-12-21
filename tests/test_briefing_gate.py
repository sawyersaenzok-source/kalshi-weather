"""Gate 3 (press briefings): synthetic data only, no network."""

from datetime import date, datetime, timedelta, timezone

from kalshi_weather import briefing_gate as G
from kalshi_weather.earnings_analysis import fee

RULES = "If the White House Press Secretary says Iran at the next Press Briefing by the White House Press Secretary, then the market resolves to Yes."


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def event(i, start, win=0, bid="0.47", ask="0.50", settle_h=2, words=2):
    """One briefing: `words` markets, quoted 1 hour before the start, settling settle_h after it."""
    e = f"KXSECPRESSMENTION-E{i:03d}"
    t = int(start.timestamp())
    candles = [[t - 3600, bid, ask, None, "5"], [t, "0.9", "0.95", None, "50"]]
    ms = {e: {"start_date": iso(start)}}
    mk = [{"ticker": f"{e}-W{j}", "event_ticker": e, "series": "KXSECPRESSMENTION", "terms": "SECPRESS.pdf",
           "result": "yes" if win else "no", "open_time": iso(start - timedelta(days=3)),
           "close_time": iso(start + timedelta(hours=1)), "settlement_ts": iso(start + timedelta(hours=settle_h)),
           "rules_primary": RULES, "title": "Will the Press Secretary say Iran?", "custom_strike": {"Word": f"W{j}"},
           "candles": candles} for j in range(words)]
    return mk, ms


def many(n, first=datetime(2027, 1, 5, 18, tzinfo=timezone.utc), **kw):
    markets, ms = [], {}
    for i in range(n):
        mk, m = event(i, first + timedelta(days=7 * i), **kw)
        markets += mk
        ms.update(m)
    return markets, ms


def test_window_needs_milestone_rules_and_dates():
    mk, ms = event(0, datetime(2027, 1, 5, 18, tzinfo=timezone.utc))
    assert G.in_window(mk[0], ms)
    assert not G.in_window(mk[0], {})                                   # no milestone, no 1-hour snapshot
    assert not G.in_window({**mk[0], "rules_primary": "If Trump says Iran..."}, ms)
    old, oms = event(1, datetime(2026, 12, 21, 18, tzinfo=timezone.utc))
    assert not G.in_window(old[0], oms)                                 # briefing before the window
    late, lms = event(2, datetime(2027, 12, 31, 22, tzinfo=timezone.utc), settle_h=4)
    assert not G.in_window(late[0], lms)                                # settles after the deadline


def test_series_names():
    assert G.is_briefing_series({"ticker": "KXLEAVITTMENTION"})
    assert G.is_briefing_series({"ticker": "KXNEWPRESSSECMENTION", "category": "Mentions", "title": "Press Sec"})
    assert not G.is_briefing_series({"ticker": "KXTRUMPMENTION", "category": "Mentions", "title": "Trump"})


def test_first_25_by_start_and_verdicts():
    markets, ms = many(30)                                              # every NO wins: +47c less the fee
    rows, order, _ = G.select(markets, ms)
    assert len(order) == 30 and order == sorted(order)
    res = G.evaluate(rows, order)
    assert res["verdict"] == "PASS" and len(res["briefings"]) == G.N_BRIEFINGS
    assert res["briefings"] == order[:25] and res["primary"]["events"] == 25
    assert abs(res["primary"]["mean"] - (0.47 - fee(0.53))) < 1e-9
    lose, lms = many(25, win=1)
    assert G.evaluate(*G.select(lose, lms)[:2])["verdict"] == "FAIL"
    few, fms = many(24)
    assert G.evaluate(*G.select(few, fms)[:2])["verdict"] == "NOT ENOUGH DATA"


def test_untradable_briefings_dont_count():
    markets, ms = many(3, bid="0.30", ask="0.45")                       # 15c spread
    assert G.select(markets, ms)[1] == []


def test_scoring_waits_for_25_or_the_deadline():
    assert not G.may_score(24, date(2027, 12, 30))
    assert G.may_score(25, date(2027, 3, 1))
    assert G.may_score(3, date(2027, 12, 31))


def test_lock_file_matches():
    assert G.changed_files() == []
