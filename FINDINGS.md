# Findings so far

Paper analysis only: no orders were placed. Every result below is scored
against Kalshi's own settlement (`result`, `expiration_value`), not our own
NWS lookup. Numbers were last reproduced on 2026-12-18 from the CSVs in
`data/` (gitignored). The commands are listed at the end.

## Bottom line

- **Prices are close to calibrated.** The clearest bias is the usual
  longshot one: brackets with a YES ask under 10c settle YES about 1 to 3
  percentage points less often than the ask implies. All 24 cities show it.
- **That bias is about the size of Kalshi's fee.** Buying NO on every
  under-10c bracket wins about 97.5% of the time, but nets about zero. With
  the fee rounded up to a whole cent per order (1-contract orders) it loses.
  With the $0.0001 rounding for direct members it makes about +0.3% on
  capital. Every bootstrap 95% interval includes zero.
- **The edge doesn't carry over between periods.** In the 24-city
  comparison, the two top-ranked cities (Miami, New York) lost money on the
  held-back months. The cities that stayed positive there are mostly thin
  markets with 2c to 7c spreads, where a 1-contract backtest at the bid
  overstates what you could actually fill.
- **Public forecasts don't beat the market.** A probability model built on
  NBM and GFS MOS forecasts is less accurate than the market's own prices
  at every snapshot and in both settlement periods. Every bootstrap
  interval excludes zero. The gap is widest at 08:00 on the day. By the
  rule set in advance, we didn't run a trading backtest.
- **The forecasts add nothing on top of the price.** A walk-forward blend
  of market and model learns to give the market a weight of 0.93 to 1.00.
  It doesn't beat the market alone. Even the best weight chosen in
  hindsight gains at most 0.0001 in log loss. Edge-of-day-high days show
  no clear exception.
- **Unknown: depth.** Hourly candles show only the best bid and ask. Larger
  orders would cut the per-contract fee (see Robustness), but nothing so far
  says how many contracts sit at those prices. The live order-book logger is
  meant to answer that.

## 1. Price calibration, NYC (`calibration.py`)

**Setup:** KXHIGHNY, about 365 market days (2025-12-17 to 2026-12-16). We
took each bracket's YES ask at three snapshots: 11:00 and 18:00 ET the day
before (D-1), and 08:00 ET on the day (D). Asks were grouped into 10c
buckets, and each bucket's average ask was compared with how often it settled
YES (Wilson 95% intervals). Results are split by settlement source: NWS CLI
(Central Park) through 2026-08-13, then The Weather Company (CLINYC) from
2026-08-14.

**Under 10c, the bucket that matters:**

| Period | Snapshot | n | Avg ask | Settled YES | 95% CI |
|---|---|---|---|---|---|
| NWS | D-1 11:00 | 504 | 4.9c | 1.8% | 0.9–3.4 |
| NWS | D-1 18:00 | 672 | 4.0c | 2.2% | 1.4–3.6 |
| NWS | D 08:00 | 776 | 2.9c | 2.2% | 1.4–3.5 |
| TWC | D-1 11:00 | 395 | 2.9c | 1.8% | 0.9–3.6 |
| TWC | D-1 18:00 | 412 | 2.6c | 1.0% | 0.4–2.5 |
| TWC | D 08:00 | 445 | 2.3c | 0.4% | 0.1–1.6 |

- Every under-10c bucket settled YES less often than its average ask. The
  gap is about 1 to 3 points.
- From 10c to 70c, almost every bucket's interval covers its average ask.
  There is no consistent bias in the middle of the range.
- Few brackets trade above 70c, so the upper buckets have small samples.

## 2. NO backtest, NYC (`backtest_no.py`)

**Rule:** at each snapshot, buy 1 NO contract at `1 - yes_bid` on every
bracket whose YES ask is under 10c. Kalshi's taker fee is
`0.07 × C × P × (1−P)`, computed under two rounding rules: up to the whole
cent per order, and up to $0.0001 (direct members).

| Snapshot | Trades | Won | P&L, cent rule | RoC | P&L, $0.0001 rule | RoC |
|---|---|---|---|---|---|---|
| D-1 11:00 | 764 | 97.9% | −$0.87 | −0.12% | +$5.22 | +0.70% |
| D-1 18:00 | 809 | 97.7% | −$2.77 | −0.35% | +$3.67 | +0.47% |
| D 08:00 | 578 | 96.7% | −$6.81 | −1.20% | −$2.25 | −0.40% |
| **All** | 2151 | 97.5% | **−$10.45** | −0.50% | **+$6.63** | +0.32% |

- The fee rounding rule decides the sign. On a 1-contract order, the
  whole-cent rounding costs about as much as the whole edge.
- D 08:00 is the worst snapshot: by then the under-10c asks are
  already low (2.9c NWS / 2.3c TWC), so there's less to collect.
- A single losing day costs about $1 (e.g. 2026-11-12, −$0.99 to −$1.00),
  which is about two months of the average gain under the $0.0001 rule.
- 1,053 bracket-snapshots were skipped because nobody was bidding YES, so
  there was no NO offer to buy.
- Median volume per traded bracket in the snapshot hour: 129 contracts
  (D-1 11:00), 68 (D-1 18:00), 615 (D 08:00).

## 3. Robustness of the NO result, NYC (`no_robustness.py`)

**Day-block bootstrap** (10,000 resamples of whole market days), 95% CI for
total P&L:

| Snapshot | Cent rule | $0.0001 rule |
|---|---|---|
| D-1 11:00 | −0.87 [−8.86, +6.33] | +5.22 [−2.75, +12.44] |
| D-1 18:00 | −2.77 [−11.56, +5.05] | +3.67 [−5.09, +11.48] |
| D 08:00 | −6.81 [−15.52, +0.99] | −2.25 [−10.91, +5.56] |
| All | −10.45 [−29.23, +6.90] | +6.63 [−12.10, +24.05] |

None of the intervals excludes zero.

**Order size:** the whole-cent rounding applies per order, so larger orders
spread it over more contracts. P&L per contract-equivalent, all snapshots
together: 1 contract −$10.45, 10 contracts +$5.58, 25 contracts +$6.30, and
+$6.70 in the limit of no rounding. **Caveat:** this assumes every contract
fills at the best price. Candles don't show depth, so this is an upper bound.

**Edge-of-day highs:** we wondered whether losses come from days when the
high is set near midnight (CLI high time before 03:00 or from 21:00 local
standard time).

- Losing days had such highs 19% of the time (7 of 36), other days 11%
  (36 of 329). One-sided Fisher exact test: p = 0.11, so this is suggestive
  but not significant.
- On those 43 edge days, the bracket containing the overnight temperature
  settled YES about 77% of the time, but was priced at only 35c to 45c.
  Over all days that bracket was fairly priced (22% to 24% won at 21c to 22c
  asks). This isn't a usable rule as it stands: you only know a day was an
  edge day once it's over.

## 4. 24-city comparison (`download_cities.py`, `city_compare.py`)

**Setup:** 24 daily-high series, settled markets from 2026-06-18 to
2026-12-18, three snapshots in each city's local time, and the $0.0001 fee
rule. Every series moved from NWS CLI to The Weather Company during the
window; Newark, San Diego, Louisville and Trenton only started in late
August.

- **Ranking period:** market days before 2026-10-17 (about 4 months).
  Cities were ranked on the mean of four ranks: under-10c gap, median
  spread, median daily volume, and NO return on capital.
- **Held back:** the last 2 months. The rules for what counts as "holding
  up" were fixed before we looked at those months.
- **"Holds up" means all of these on the held-back days:** under-10c gap
  below 0, NO P&L above 0, spread no more than 2× its ranking-period value,
  and volume at least 0.5× its ranking-period value.

**Results:**

- **The longshot bias is everywhere.** The under-10c gap was negative in
  all 24 cities in the ranking period (−0.02 to −3.16 points). In the
  held-back months it was negative in 23, and zero in Austin.
- **Ranking-period NO P&L:** only Miami's interval excluded zero
  (+$14.80, CI [+5.97, +21.50]). With 24 cities, about one would do that by
  chance alone.
- **Top-ranked cities failed the held-back test.** Miami (rank 1) made
  −$0.50 in the held-back months and New York (rank 2) −$0.13.
- **Seven cities held up:** Denver, Chicago, Newark, Oklahoma City,
  San Antonio, Louisville, Trenton.
  - Of those, only **Denver** (+$3.79) and **Chicago** (+$4.35) have
  1c median spreads and real volume (38k to 53k contracts per day).
  Their held-back intervals still include zero.
  - Newark and Trenton have held-back intervals above zero, but their median
    spreads are 6c to 7c and they trade only about 2k to 3k contracts per
    day. A 1-contract backtest filled at the bid isn't realistic there.
- **New Orleans** made +$7.03 in the held-back months (CI [+6.32, +7.74]),
  but failed because its volume halved.

This is why the live logger starts with **NYC** (deepest market), and with
**Chicago** and **Denver** (liquid and held up).

## 5. Forecast probability model vs the market, NYC (`forecast_model.py`)

**Setup:** KXHIGHNY, same 365 days and the same three snapshots.

- **Forecast:** the latest NBM (NBS) run and the latest GFS MOS run that
  were available at the snapshot time (by `available_at_utc`, so no
  look-ahead). The forecast high is the larger of `daytime_max_f` and
  `max_hourly_in_climate_day_f`. The main model averages the two; each one
  alone is reported as well.
- **Probabilities:** we treat the high as Normal(forecast + bias, sigma)
  and work out each bracket's chance of holding it. bias and sigma are the
  mean and SD of the model's errors at that snapshot over the previous
  60 days. Day D only uses days up to D−2, because D−1 hasn't settled yet
  at the day-before snapshots. At least 20 past errors are required, and
  sigma is at least 1 °F.
- **Market:** for each bracket, the mid between YES bid and YES ask, from
  the hourly candle at the snapshot. The mids are scaled so each day sums
  to 1.
- **Scoring:** against Kalshi's `result`. Each snapshot covers 340 to 344
  days, the same days for model and market.
- **Fixed in advance:** all of these settings, and the rule that a trading
  backtest runs only if the main model has both lower Brier and lower log
  loss than the market.
- **Missing highs:** for 27 days Kalshi left `expiration_value` blank. For
  those, the NWS CLI high was used to train the forecast errors. It fell
  inside Kalshi's winning bracket on all 365 days.

**Forecast accuracy** (settled high minus forecast, all days): each model's
mean absolute error is 2.1 to 2.2 °F. Averaging NBM and GFS cuts that to
1.9 to 2.0 °F (SD about 2.5 °F). The model is reasonably well calibrated:
its 80% intervals held the actual high 82% of the time, and its 50%
intervals 51% to 56%.

**Model vs market** (NBM+GFS average; lower is better; difference is model
minus market, with a day bootstrap 95% CI):

| Snapshot | Period | Days | Brier model | Brier market | Brier diff [CI] | Log loss model | Log loss market | Log loss diff [CI] |
|---|---|---|---|---|---|---|---|---|
| D-1 11:00 | NWS | 217 | 0.745 | 0.700 | +0.045 [+0.014, +0.076] | 1.507 | 1.380 | +0.127 [+0.050, +0.204] |
| D-1 11:00 | TWC | 123 | 0.663 | 0.565 | +0.098 [+0.054, +0.142] | 1.219 | 1.025 | +0.195 [+0.094, +0.299] |
| D-1 18:00 | NWS | 219 | 0.728 | 0.657 | +0.071 [+0.039, +0.104] | 1.455 | 1.252 | +0.202 [+0.122, +0.284] |
| D-1 18:00 | TWC | 125 | 0.663 | 0.533 | +0.129 [+0.086, +0.173] | 1.233 | 0.960 | +0.273 [+0.179, +0.368] |
| D 08:00 | NWS | 219 | 0.718 | 0.550 | +0.168 [+0.122, +0.217] | 1.417 | 1.024 | +0.393 [+0.293, +0.498] |
| D 08:00 | TWC | 125 | 0.638 | 0.467 | +0.171 [+0.101, +0.244] | 1.202 | 0.808 | +0.395 [+0.237, +0.585] |
| **All** | **All** | 1028 | **0.703** | **0.594** | **+0.109 [+0.083, +0.134]** | **1.372** | **1.114** | **+0.258 [+0.200, +0.315]** |

- **The market is more accurate in every row.** That holds for the
  average model and for NBM and GFS alone; each alone does worse than the
  average (overall Brier +0.153 and +0.151). **Gate failed, so no trading
  backtest.** Trading on a model that's less accurate than the price would
  just mean paying the spread and fees to bet on worse probabilities.
- **The model is calibrated but not sharp enough.** On average it gives
  the most likely bracket 39% to 43%. The market gives it 42% at D-1 11:00,
  47% at D-1 18:00 and 55% at D 08:00. With a forecast SD of about 2.4 °F
  and brackets 2 °F wide, the model can't concentrate as much probability
  as the market does.
- **The gap grows toward the market day.** At D 08:00 the newest runs we
  can use are the 06Z GFS and the 06Z/07Z NBM. By then the market has
  overnight observations and fresher, higher-resolution models (HRRR, NBM
  hourly and others) that this archive doesn't include.

## 6. Does the forecast add information to the market? NYC (`forecast_blend.py`)

**Setup:** same day-snapshots, model and market probabilities as section 5.

- **Blend:** p = w × market + (1 − w) × model, where w is the weight on the
  market.
- **Choosing w:** for each snapshot, w is the grid value (0 to 1, steps of
  0.01) with the lowest log loss over all earlier scored days up to D−2,
  whose outcomes were known. At least 30 past days are required, so 935
  day-snapshots are scored. Ties go to the market.
- **w = 1** means the forecast adds nothing.
- **Fixed in advance:** all of these settings.

**Learned weight on the market:**

| Snapshot | Median | Range | Final |
|---|---|---|---|
| D-1 11:00 | 0.93 | 0.55–1.00 | 0.98 |
| D-1 18:00 | 1.00 | 0.81–1.00 | 1.00 |
| D 08:00 | 1.00 | 1.00 on every day | 1.00 |

At D 08:00 the blend *is* the market.

**Blend vs market** (difference is blend minus market; negative means the
blend is better; day bootstrap 95% CI):

| Snapshot | n | Brier diff [CI] | Log loss diff [CI] |
|---|---|---|---|
| D-1 11:00 | 309 | +0.0022 [−0.0012, +0.0054] | +0.0067 [−0.0026, +0.0155] |
| D-1 18:00 | 313 | +0.0008 [+0.0000, +0.0016] | +0.0025 [−0.0008, +0.0052] |
| D 08:00 | 313 | 0 (identical) | 0 (identical) |
| **All** | 935 | **+0.0010 [−0.0003, +0.0022]** | **+0.0031 [−0.0009, +0.0066]** |

The blend is slightly *worse* than the market (the point estimates are
positive), because the weight it learns from the past doesn't carry over.
By settlement period, it's also slightly worse in both: NWS +0.0040 and
TWC +0.0016 in log loss, CIs including zero.

**Best weight in hindsight** (look-ahead, an upper bound only): the single
best w for all scored days is 0.98 at D-1 11:00, which gains 0.0001 in log
loss. At D-1 18:00 and D 08:00 it's 1.00 (no gain). Even with perfect
hindsight, these forecasts carry almost nothing the price doesn't already
have.

**Edge-of-day-high days** (NWS CLI high before 03:00 or from 21:00 local
standard time; 28 of the scored days). This split uses the day's outcome,
so it's a diagnostic, not something you could trade on:

| Group | n | Brier diff [CI] | Log loss diff [CI] |
|---|---|---|---|
| Edge days, D-1 11:00 | 28 | −0.0076 [−0.0260, +0.0089] | −0.0261 [−0.0924, +0.0269] |
| Edge days, all snapshots | 84 | −0.0025 [−0.0106, +0.0048] | −0.0108 [−0.0433, +0.0136] |
| Other days, all snapshots | 851 | +0.0014 [+0.0002, +0.0025] | +0.0044 [+0.0016, +0.0073] |

- **Edge days:** the blend's point estimate is slightly better, but 28
  days is far too few to tell; every interval includes zero.
- **The model alone is worse on edge days:** compared with the market, its
  Brier is +0.163 worse there (CI +0.036 to +0.294) and +0.100 worse on
  other days. So these forecasts don't see highs set near midnight any
  better than the market does.
- **Other days:** the blend is slightly but measurably worse than the
  market.

## Open questions

1. **Depth:** how many contracts actually rest at the best NO price on
   under-10c brackets? This decides whether the 10-to-25-contract fee
   saving is real. The live order-book logger will answer it.
2. **Forecasts:** NBM/GFS MOS text forecasts lose to the market (section
   5), and add nothing on top of it (section 6). Any forecast edge would
   need inputs the market might be slow to use: hourly NBM, HRRR, or live
   observations on the day, especially for highs set near midnight.
   Untested.
3. **Fee status:** which fee rounding applies to this account?

## Reproducing

```powershell
$M = "data/kxhighny_20251218_20261218_markets.csv"
$C = "data/kxhighny_20251218_20261218_candles_1h.csv"
python -m kalshi_weather.calibration --markets $M --candles $C
python -m kalshi_weather.backtest_no --markets $M --candles $C --cli data/knyc_cli_2025_2026.json
python -m kalshi_weather.no_robustness --markets $M
python -m kalshi_weather.city_compare
python -m kalshi_weather.forecast_model --markets $M --candles $C --forecasts data/knyc_mos_20251217_20261216.csv --cli data/knyc_cli_2025_2026.json
python -m kalshi_weather.forecast_blend --markets $M --candles $C --forecasts data/knyc_mos_20251217_20261216.csv --cli data/knyc_cli_2025_2026.json
```

The input CSVs come from `history.py`, `forecasts.py` and
`download_cities.py`. They're in `data/`, which is gitignored, so a fresh
clone has to download them again.
