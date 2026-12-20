from datetime import date

from kalshi_weather.openrouter_check import classify, event_days, parse_value, row_tokens, rows_of


def test_event_days_from_rules():
    assert event_days("If the OpenRouter token usage for Dec 14\u201320, 2026 is above 447T tokens, then",
                      "KXTOKENUSE-26DEC21") == (date(2026, 12, 14), date(2026, 12, 20))
    assert event_days("If the OpenRouter AI token usage for December 2026 (Nov 30\u2013Dec 27) is above 975T",
                      "KXTOKENUSEM-26DEC28") == (date(2026, 11, 30), date(2026, 12, 27))
    assert event_days("If the OpenRouter AI token usage for January 2027 (Dec 28\u2013Jan 24) is above 1T",
                      "KXTOKENUSEM-27JAN25") == (date(2026, 12, 28), date(2027, 1, 24))


def test_parse_value():
    assert parse_value("250.018651245405") == (250.018651245405, False)
    assert parse_value("166T") == (166.0, True)
    assert parse_value("113") == (113.0, True)
    assert parse_value("No") is None


def test_rows_and_tokens():
    assert rows_of({"data": [{"a": 1}]}) == [{"a": 1}]
    assert row_tokens({"prompt_tokens": 2, "completion_tokens": 3}) == 5
    assert row_tokens({"total_tokens": 7}) == 7
    assert classify(402).startswith("NEEDS CREDIT") and classify(200).startswith("WORKS")
