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
5. **Score after settlement:** after a market settles, record Kalshi's settled
   result and recorded high (`result`, `expiration_value`), then score the bot: paper profit and loss, plus forecast and probability
   accuracy (for example, Brier score and forecast error).

## Findings so far

`FINDINGS.md` has what we've tested and the results: calibration, the NO
backtest, robustness checks, and the 24-city comparison. Read it before you
propose a new strategy or analysis, and update it whenever a new analysis
produces results.

## Domain rules (easy to get wrong)

- **Settlement source varies by market. Read it from each market's rules;
  don't assume NWS CLI.** Each market's `rules_primary` names both the station
  and the data source, and both can change over time. For example, NYC
  `KXHIGHNY` markets through 2026-08-13 settled on "Central Park, New York" per
  the NWS Daily Climate Report. From 2026-08-14 they settle on "New York City
  (CLINYC)" according to The Weather Company.
  Store the source and station with every market (see
  `kalshi_weather/history.py`: `settlement_source()`, `station()`). Forecast
  against the station named in the rules, not just "the city".
- **Ground truth for scoring is Kalshi's own settlement:** the market's
  `result` (`yes`/`no`) and `expiration_value` (the recorded high). Do not
  score against our own NWS lookup. NWS observations may be logged for
  comparison only.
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
- **Kalshi historical cutoff:** markets settled before `GET /historical/cutoff`
  → `market_settled_ts` are served only by `/historical/markets` and
  `/historical/markets/{ticker}/candlesticks`. Historical candle fields drop
  the `_dollars` and `_fp` suffixes (for example, `close` instead of
  `close_dollars`). The cutoff moves forward, so query both endpoint sets and
  deduplicate by ticker.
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
- Solo repo: commit straight to `main` (no feature branch needed). Still commit or push only
  when asked.

## Live logger

`python -m kalshi_weather.live_logger` takes one read-only snapshot: the full
order book of every open KXHIGHNY / KXHIGHCHI / KXHIGHDEN market, plus the
latest NBM run from IEM for each station named in the rules (KNYC, KMDW,
KDEN). It saves the snapshot to `data/live/YYYY-MM-DD/*.json.gz` and adds a
line to `data/live/runs.csv`. The Windows task `KalshiWeatherLiveLogger` runs
it every 15 minutes (`scripts/install_live_logger_task.ps1`). The laptop can
sleep, so check `runs.csv` for gaps before you analyze the data.

The repo is outside the folder OneDrive syncs, and `data/` is gitignored. The
hourly task `KalshiWeatherBackup` (`scripts/install_backup_task.ps1`) copies
`data/live` one way to `%OneDrive%\kalshi-weather-backup\data\live`. Run
`scripts/backup_data.ps1 -All` to copy the rest of `data/` after a new
download.

**Bulk downloads must never cost a scheduled logger a run.** Kalshi's rate limit is shared, and
a download running flat out has made the loggers miss runs. Pace every bulk download (one
request at a time, at least 0.4 s apart) and pause it for the first 75 s after each logger run
time: :00, :15, :30, :45 (weather) and :10, :25, :40, :55 (Zillow). `maker_check.PoliteClient`
does both. After a download, check both `runs.csv` files for missed runs. From 2027-01-05 to
2027-01-18, while the Zillow recorders run, keep downloads light: small, one at a time, nothing
open-ended. Run none at all from 6 PM ET on January 5 to noon ET on January 6, 2027 (23:00 UTC
January 5 to 17:00 UTC January 6), the every-minute recording window.
