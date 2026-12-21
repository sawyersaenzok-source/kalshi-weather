import math

from kalshi_weather.earnings_analysis import (build, classify, fee, fit_logistic, milestone_map, quote_at,
                                              series_suffix, word_key)
from kalshi_weather.earnings_history import is_earnings_series


def test_series_selection():
    assert is_earnings_series({"ticker": "KXEARNINGSMENTIONMETA"})
    assert is_earnings_series({"ticker": "KXMENTIONEARNMU"})
    assert is_earnings_series({"ticker": "KXEARNIGNSMENTIONJPM"})
    assert is_earnings_series({"ticker": "KXBRKEM"})
    assert is_earnings_series({"ticker": "KXFOO", "tags": ["Earnings mentions"]})
    assert not is_earnings_series({"ticker": "KXTSLAEARN"})
    assert not is_earnings_series({"ticker": "KXBRKEMX"})
    assert series_suffix("KXMENTIONEARNCCL") == series_suffix("KXEARNINGSMENTIONCCL") == "CCL"
    assert series_suffix("KXBRKMENTION") == "BRK"


def test_word_key():
    assert word_key("Muse (3+ times)") == ("muse", 3)
    assert word_key("VR / Virtual Reality") == ("vr/virtual reality", 1)
    assert word_key("  Tariff  ") == ("tariff", 1)
    assert word_key("AI (10+ times)") == ("ai", 10)


def test_fee_rounds_up():
    assert fee(0.5) == 0.0175
    assert fee(0.03) == 0.0021  # 0.002037 -> up


def test_quote_at_staleness():
    cs = [[100, "0.40", "0.45", "0.42", "1"], [3700, "0.41", "0.44", "0.42", "1"]]
    assert quote_at(cs, 3700) == (0.41, 0.44)
    assert quote_at(cs, 3699) == (0.40, 0.45)
    assert quote_at(cs, 3700 + 7201) is None
    assert quote_at(cs, 50) is None


def test_milestone_map_uses_primary_and_main():
    ms = [{"primary_event_tickers": ["A-1"], "start_date": "2026-01-01T21:00:00Z", "last_updated_ts": "1"},
          {"primary_event_tickers": [], "details": {"main_game_event_ticker": "B-1"},
           "start_date": "2026-01-02T21:00:00Z", "last_updated_ts": "1"},
          {"primary_event_tickers": ["A-1"], "start_date": "2026-01-01T22:00:00Z", "last_updated_ts": "2"}]
    m = milestone_map(ms)
    assert m["A-1"]["start_date"].startswith("2026-01-01T22") and "B-1" in m


def _r(event, start, base, win, n=1, company="X"):
    return {"event": event, "start": start, "base": base, "n_min": n, "win": win, "company": company}


def test_classify_types_and_last_hit():
    rows = [_r("E1", 1, "ai", 1), _r("E1", 1, "cloud", 0),
            _r("E2", 2, "ai", 0), _r("E2", 2, "tariff", 1),
            _r("E3", 3, "ai", 1), _r("E3", 3, "cloud", 1), _r("E3", 3, "ai", 1, n=3)]
    classify(rows)
    t = {(r["event"], r["base"], r["n_min"]): (r["type"], r["last_hit"]) for r in rows}
    assert t[("E1", "ai", 1)] == ("first", None)
    assert t[("E2", "ai", 1)] == ("repeat", 1)
    assert t[("E2", "tariff", 1)] == ("new", None)
    assert t[("E3", "ai", 1)] == ("repeat", 0)
    assert t[("E3", "cloud", 1)] == ("repeat", None)  # offered 2 events back, not consecutive
    assert t[("E3", "ai", 3)] == ("new", None)        # count threshold is a different word key


def _market(ticker, word, result, candles, open_time="2026-01-01T00:00:00Z"):
    return {"ticker": ticker, "event_ticker": "KXEARNINGSMENTIONX-26JAN05", "custom_strike": {"Word": word},
            "result": result, "candles": candles, "open_time": open_time, "volume_fp": "10",
            "rules_secondary": ""}


def test_build_snapshots_and_timing_check():
    start = 1767650400  # 2026-01-05T22:00Z
    ms = {"KXEARNINGSMENTIONX-26JAN05": {"start_date": "2026-01-05T22:00:00Z", "details": {"ticker": "x"}}}
    cs = [[start - 24 * 3600, "0.30", "0.35", "", "5"], [start - 3600, "0.50", "0.52", "", "5"],
          [start + 3600, "0.99", "1.00", "", "500"]]
    rows, info = build([_market("T1", "Cloud", "yes", [c[:] for c in cs]),
                        _market("T2", "Event does not qualify", "no", [])], ms)
    assert len(rows) == 1 and rows[0]["company"] == "X"
    assert rows[0]["D-1"] == {"bid": 0.30, "ask": 0.35} and rows[0]["H-1"] == {"bid": 0.50, "ask": 0.52}
    assert info["dropped: does-not-qualify strike"] == 1
    bad = [[start - 48 * 3600, "0.3", "0.4", "", "900"], [start + 3600, "0.9", "1", "", "5"]]
    rows, info = build([_market("T3", "AI", "yes", bad)], ms)
    assert rows == [] and info["events dropped: volume peak outside call window"] == 1


def test_logistic_recovers_signal():
    X, y = [], []
    for i in range(400):
        x = (i % 20 - 10) / 5
        p = 1 / (1 + math.exp(-(0.5 + 1.5 * x)))
        X.append([1, x])
        y.append(int((i * 7919 % 1000) / 1000 < p))
    b = fit_logistic(X, y)
    assert 0.8 < b[1] < 2.5


from kalshi_weather.earnings_8k import count_word, exhibit_url, html_to_text, pick_release  # noqa: E402


def test_word_forms_follow_kalshi_rules():
    t = ("Tariffs rose. The tariff's effect; pro-tariff views. Supertariff no. Cloud-based AI, "
         "artificial intelligence. Immigration up; immigrant's view. Companies and a company.")
    assert count_word("tariff", t) == 3            # plural, possessive, hyphenated; not fused
    assert count_word("cloud", t) == 1             # hyphenated compound counts
    assert count_word("ai", t) == 1                # expanded form doesn't count
    assert count_word("immigrant", t) == 1         # "Immigration" doesn't count
    assert count_word("company", t) == 2           # y -> ies plural
    assert count_word("vr/virtual reality", "We love virtual  reality.") == 1
    assert count_word("veterans", "a veteran") == 0  # plural word: singular doesn't count


def test_exhibit_and_release_pick():
    idx = ('<tr><td>1</td><td>8-K</td><td><a href="/ix?doc=/Archives/edgar/data/1/a/x8k.htm">x8k.htm</a></td>'
           '<td>8-K</td></tr><tr><td>2</td><td>PRESS RELEASE</td><td><a href="/Archives/edgar/data/1/a/ex991.htm">'
           'ex991.htm</a></td><td>EX-99.1</td></tr><tr><td>3</td><td></td><td><a href="/Archives/edgar/data/1/a/'
           'ex992.htm">ex992.htm</a></td><td>EX-99.2</td></tr>')
    assert exhibit_url(idx) == "/Archives/edgar/data/1/a/ex991.htm"
    assert html_to_text("<p>A&amp;B&nbsp;<b>c</b></p>") == "A&B c"
    start = 1_000_000
    fs = [{"items": "2.02,9.01", "acceptance": start - 1800, "accession": "a"},
          {"items": "2.02,9.01", "acceptance": start - 5 * 86400, "accession": "old"},
          {"items": "5.02", "acceptance": start - 60, "accession": "other"}]
    assert pick_release(fs, start)[0]["accession"] == "a"
    late = [{"items": "2.02", "acceptance": start + 600, "accession": "late"}]
    assert pick_release(late, start) == (None, "8-K after call start")
    assert pick_release([], start) == (None, "no 2.02 8-K")


# --------------------------------------------------------------- Gate 2 lock

def test_gate2_rule_verdict_and_lock():
    from kalshi_weather import earnings_gate2 as g

    base = {"event": "E", "date": "2027-02-01", "in_release": 0, "after_release": True, "mid": 0.5, "bid": 0.48,
            "win": 0, "n_min": 1, "type": "repeat"}
    assert len(g.rule_quotes([base])) == 1
    for change in ({"date": "2027-01-11"}, {"date": "2027-06-01"}, {"in_release": 1}, {"after_release": False},
                   {"mid": 0.95}):
        assert g.rule_quotes([{**base, **change}]) == []
    assert abs(g.no_pnl(base) - (0.48 - 0.0175)) < 1e-9          # fee 0.07*.52*.48 = .017472 -> .0175
    assert abs(g.no_pnl({**base, "win": 1}) - (0.48 - 1 - 0.0175)) < 1e-9
    assert g.verdict({"events": 199, "lo": 0.01}) == "NOT ENOUGH DATA"
    assert g.verdict({"events": 200, "lo": 0.01}) == "PASS"
    assert g.verdict({"events": 200, "lo": -0.01}) == "FAIL"
    # one win and one loss across calls, count and new words kept out of the primary
    rows = [{**base, "event": "A"}, {**base, "event": "B", "win": 1}, {**base, "event": "C", "n_min": 3}]
    res = g.evaluate([], rows, {})
    assert res["primary"]["n"] == 2 and res["watch"]["count words"]["n"] == 1 and res["verdict"] == "NOT ENOUGH DATA"
    assert g.changed_files() == []


def test_gate2_refuses_to_score_early(monkeypatch, tmp_path):
    from kalshi_weather import earnings_gate2 as g

    monkeypatch.setattr(g, "OUT", tmp_path)
    monkeypatch.setattr(g, "SCORE_FROM", g.date(2999, 6, 1))
    monkeypatch.setattr(g, "fetch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("downloaded")))
    assert g.main(["--score"]) == 1
    (tmp_path / "result.json").write_text("{}")
    assert g.main(["--score"]) == 1
