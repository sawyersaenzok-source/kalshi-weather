# Kalshi Weather Bot

A bot that compares Kalshi daily high-temperature markets to National Weather
Service (NWS) forecasts, logs both, and scores its own calls after each market
settles.

**PAPER TRADING ONLY.** The bot must never place, modify, or cancel real
orders on Kalshi. It records the trades it *would* make so they can be scored
later. Do not add code that calls Kalshi's order endpoints, and do not add
live-trading behind a flag, unless the user explicitly asks for it.

## What the bot does

1. **Fetch markets:** pull the open Kalshi daily-high-temperature markets
   (one event per city per day, split into temperature-range brackets) and
   their current prices.
2. **Fetch forecasts:** get the NWS forecast high for the same location and
   date from the NWS API (`api.weather.gov`).
3. **Compare:** turn the forecast into a probability for each bracket and
   compare it with the price Kalshi implies. Record a paper trade wherever the
   difference beats a set threshold.
4. **Log everything:** save every market snapshot, forecast, model
   probability, and paper trade with a UTC timestamp, so any run can be
   replayed and audited.
5. **Score after settlement:** after a market settles, record the actual high,
   then score the bot: paper profit and loss, plus forecast and probability
   accuracy (for example, Brier score and forecast error).

## Domain rules (easy to get wrong)

- **Settlement source:** Kalshi settles these markets on the NWS **Daily
  Climate Report (CLI)** for one specific station (for example, NYC is Central
  Park, not JFK or LGA). Always forecast and score against the station named
  in the market's rules, not just "the city".
- **Climate day:** the reported high covers local *standard* time, midnight to
  midnight. During daylight saving time, that day runs 1:00 AM to 1:00 AM local
  clock time. Keep this in mind when matching forecasts and observations to a
  market date.
- **Temperatures are whole °F.** Bracket edges are inclusive or exclusive
  depending on the market. Read the bracket's own bounds, don't assume.
- **NWS API:** it's free with no key, but every request must send a
  descriptive `User-Agent` header identifying the app. Forecasts are looked up
  through `/points/{lat},{lon}`, which gives the gridpoint forecast URLs.
  Respect rate limits and cache the points lookups.
- **Kalshi API:** reading market data doesn't need authentication. Any
  credentials go in `.env` and are never committed or logged.

## Development

Windows, Python 3.14, virtual environment in `.venv`.

```powershell
# create / activate the environment
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# run tests
pytest
```

- Pin dependency versions in `requirements.txt`.
- Secrets and settings go in `.env` (gitignored), loaded with `python-dotenv`.
- Runtime data and logs go in `data/` / `logs/` (gitignored).
- Tests must not hit live APIs. Use recorded or fixture responses.
