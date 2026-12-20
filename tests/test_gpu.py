from datetime import date

from kalshi_weather.gpu_analysis import implied_median, pava_decreasing, weekly_changes
from kalshi_weather.gpu_history import gpu_market_row, kind_and_date, ornn_settled

R2 = ("The market resolves based on the value of H100 SXM compute per hour as reported by Ornn "
      "(https://dashboard.ornnai.com/). Revisions to the underlying made after expiration will not be accounted for.")


def _m(**kw):
    base = {"ticker": "KXH100WS-26OCT09-4.000", "event_ticker": "KXH100WS-26OCT09", "strike_type": "greater",
            "floor_strike": 4, "yes_sub_title": "Above $4.00", "result": "no", "expiration_value": "2.79",
            "rules_primary": "If the value of NVIDIA H100 compute per hour is above $4 on Oct 09, 2026 at 4 PM ET, "
                             "then the market resolves to Yes.", "rules_secondary": R2}
    base.update(kw)
    return base


def test_kinds_from_rules():
    assert kind_and_date("If the value of H100 SXM compute per hour is above 2.93 on Sep 4, 2026, then the market "
                         "resolves to Yes.", "KXH100W-26SEP04") == ("point", "2026-09-04", "")
    assert kind_and_date("If the value of NVIDIA H100 compute per hour is above $4 on Oct 09, 2026 at 4 PM ET, then",
                         "KXH100WS-26OCT09") == ("point", "2026-10-09", "4 PM ET")
    assert kind_and_date("If the average value of NVIDIA H100 compute per hour is above $4 in August 2027, then",
                         "KXH100MS-27AUG") == ("average", "2027-08-31", "")
    assert kind_and_date("If the value of H100 SXM compute per hour is above $3.53 by Jun 30, 2026, then",
                         "KXH100Q-26JUN30") == ("by", "2026-06-30", "")


def test_market_row_and_settled_bounds():
    rows = [gpu_market_row(_m(), "historical"),
            gpu_market_row(_m(ticker="KXH100WS-26OCT09-2.500", floor_strike=2.5, yes_sub_title="Above $2.50",
                              result="yes"), "historical")]
    assert rows[0]["chip"] == "H100" and rows[0]["kind"] == "point" and rows[0]["threshold"] == "4"
    assert rows[0]["index_name"] == "NVIDIA H100 compute per hour"
    assert rows[0]["settlement_source"] == "Ornn" and rows[0]["source_url"] == "https://dashboard.ornnai.com/"
    (s,) = ornn_settled(rows)
    assert s["value"] == "2.79" and s["yes_lower_bound"] == "2.5" and s["no_upper_bound"] == "4"
    assert s["consistent"] is True


def test_pava_and_median():
    got = pava_decreasing([0.9, 0.6, 0.7, 0.2])
    assert all(abs(a - b) < 1e-9 for a, b in zip(got, [0.9, 0.65, 0.65, 0.2])) and len(got) == 4
    assert abs(implied_median([(2.0, 0.8), (3.0, 0.4)]) - 2.75) < 1e-9
    assert implied_median([(2.0, 0.8), (3.0, 0.6)]) is None  # 0.5 not bracketed


def test_weekly_changes_need_consecutive_weeks():
    wv = {"H100": {date(2026, 9, 4): 2.0, date(2026, 9, 11): 2.2, date(2026, 9, 25): 2.0}}
    rows = weekly_changes(wv)
    assert len(rows) == 1 and rows[0]["date"] == date(2026, 9, 11) and rows[0]["prev_change"] is None
