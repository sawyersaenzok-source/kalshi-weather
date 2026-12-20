"""The 20 scouting candidates, chosen 2026-12-19 from metadata only.

Fixed before any calibration was run. Used for the choice: settlement rules, close
times, listing frequency, volume and current spreads. Not used: prices against results.

Wanted: at least 3 settlement dates in the last 6 months, low attention, and a
settlement number that is partly or wholly set by free public data before trading
closes. Sibling series with the same rules (cities, hubs, states) are one candidate.

known = how much of the number should be public before the close, from the rules:
  3  all or nearly all of it
  2  most of it, or a close proxy
  1  some of it
These are judgements from reading the rules, not measurements.
"""

import json
import re

from kalshi_weather.series_scan import OUT

_SPEC = [
    ("spr_level", r"KXSPRLVL", 2, "Last week's SPR level plus announced DOE sale/exchange deliveries"),
    ("tga_balance", r"KXTGAW", 2, "Daily Treasury Statement through the prior business day, plus auction settlements"),
    ("ercot_weekly", r"KXERCOT(HOU|NORTH|WEST)W", 3, "Average of 15-minute prices ERCOT has already posted"),
    ("pjm_weekly", r"KXPJM\w+W", 2, "Average of hourly prices; preliminary values post during the week"),
    ("miso_weekly", r"KXMISOINDW", 2, "Average of hourly prices; preliminary values post during the week"),
    ("tsa_weekly", r"KXTSAW", 2, "TSA posts daily counts during the week; last days missing"),
    ("tsa_daily", r"KXTSAD", 1, "Same weekday last week and last year, plus holiday calendar"),
    ("city_rain_month", r"KXRAIN[A-Z]{3,4}M", 2, "NWS month-to-date total plus the forecast"),
    ("tornado_month", r"KXTORNADO", 3, "SPC month-to-date preliminary count"),
    ("gas_cpi", r"KXUSGASCPI", 2, "Daily/weekly pump prices for the whole month, plus BLS seasonal factors"),
    ("state_gas_level", r"KXAAAGASD[A-Z]{2}", 2, "Yesterday's AAA state price (series ended mid-November)"),
    ("state_gas_change", r"KXAAAGASCD[A-Z]{2}", 1, "AAA state price history; book can outlast AAA's ~3 AM ET update"),
    ("nj_gas_weekly", r"KXAAAGASWNJ", 2, "Daily AAA New Jersey price up to the day before"),
    ("ercot_peak", r"KXTXERCOTPEAKD", 2, "ERCOT's own load forecast, then actual hourly load through the day"),
    ("openrouter_open_share", r"KXOPENSOURCESHAREOR", 3, "OpenRouter's public chart; the week is over before the close"),
    ("openrouter_tokens", r"KXTOKENUSEM?", 3, "OpenRouter's public daily totals; the UTC week ends 5 hours before the close"),
    ("vercel_open_share", r"KXOPENSOURCESHARE", 3, "Vercel's public chart; the day can be over before the close"),
    ("vercel_lab_share", r"KX\w+V(REQ|SPEND)|KXOSSPEND", 2, "Vercel's public charts for earlier days and the day in progress"),
    ("chicken_wings", r"KXCHICKENWINGM", 3, "Mean of weekly USDA reports, most already published"),
    ("zillow_homes", r"KX(?!\w*STATE)[A-Z]+HOME", 2, "Zillow's smoothed index history and monthly forecast"),
]


SOURCE = {"zillow_homes": "Zillow"}  # the ticker pattern alone also matches unrelated series


def _load() -> list[dict]:
    path = OUT / "series.json"
    series = json.loads(path.read_text()) if path.exists() else []
    out = []
    for cid, rx, known, why in _SPEC:
        need = SOURCE.get(cid, "")
        match = sorted(s["ticker"] for s in series if re.fullmatch(rx, s["ticker"])
                       and (not need or any(need in x.get("name", "") for x in s.get("settlement_sources") or [])))
        out.append({"id": cid, "pattern": rx, "known": known, "public_data": why, "series": match})
    return out


CANDIDATES = _load()

# Also flagged as partly predictable from public data, but not shortlisted. Reason in the text.
OTHER_FLAGS = [
    (r"KX30YMORTW", "Daily lender rate surveys; high attention"),
    (r"KXAAAGAS(D|W|M|MAXM|MINM)|KXDIESEL(D|W|MON)", "AAA daily price; high attention, gas already tested (sections 7-9)"),
    (r"KX(ANTH|DEEP|GOOG|OPEN|BABA|TENCENT|XIAOMI|ZAI)SHARE", "OpenRouter public share chart; high attention or ended"),
    (r"KXCPINDEX|KXCPI(YOY|CORE|COREYOY)?|KXUSEDCARCPI|KXAIRFARECPI|KXSHELTERCPI", "Public price inputs; heavily forecast or weak proxy"),
    (r"KXSOFRD", "Same-day repo rates are mostly not free before the close"),
    (r"KXNFCI", "Public market data; only 3 settlements"),
    (r"KXJOBLESSCLAIMS|KXCONTCLAIMS", "State-level claims; partial and noisy"),
    (r"KXEIACRUDEW", "Industry survey the day before isn't free data"),
    (r"KXUSHOMEINVENT", "Realtor.com weekly data; only 3 settlements"),
    (r"KXAVGTK?[A-Z]{3}", "Daily highs/lows already observed; series ended in October"),
    (r"KX\d+YRDIR[HL][MW]", "Running high/low of published yields; the rest is a rate bet"),
    (r"KXAAAGASMTX|KXDIESELMONAK", "AAA state price; about one settlement a month"),
]


def flag(ticker: str) -> tuple[str, str]:
    """(flag, reason) for one series: 'shortlist', 'other' or ''."""
    for c in CANDIDATES:
        if ticker in c["series"]:
            return "shortlist:" + c["id"], c["public_data"]
    for rx, why in OTHER_FLAGS:
        if re.fullmatch(rx, ticker):
            return "other", why
    return "", ""
