# Findings so far

Paper analysis only: no orders were placed. Every result below is scored
against Kalshi's own settlement (`result`, `expiration_value`), not our own
NWS lookup. Numbers were last reproduced on 2026-12-18 (sections
10 to 12: 2026-12-19; sections 13 to 17: 2026-12-20; sections 18 to 20: 2026-12-21) from the CSVs in `data/` (gitignored). The commands are listed at the end.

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
- **AAA gas: our model loses to the market (section 8).** A walk-forward
  model on AAA momentum and published wholesale prices is less accurate than
  the daily markets' own prices at every snapshot, so no trading backtest.
- **AAA gas calibration (section 7): no edge shown yet.** YES asks are too high at
  every price, but much of that is wide spreads in the early months. Two
  leads, daily markets late in the evening and weekly markets on Thursdays,
  are in a locked forward test on markets settling from 2026-12-19 (section
  9). AAA follows wholesale prices over about two
  weeks, but its own previous daily change predicts it better.
- **Scouting all 18,226 Kalshi series (section 10): no established edge in the
  20 best candidates.** Most have few quotes tight enough to trade, and every
  apparent bias on tradable quotes rests on 5 or fewer settlement dates.
- **TSA passenger counts: a simple model loses to the price at all 18 snapshots
  (section 12).** The other two scouting picks are parked untested: ERCOT because
  little trades, OpenRouter because it needs a paid key (section 14).
- **Zillow's numbers get out early (section 11).** Metro values were in a press
  release 9 days before the data files. The next one is expected January 6.
- **GPU compute (Ornn index, section 13): nothing to trade right now.** Kalshi pulled
  these markets in August. The last regular one settled 2026-10-09, and the long-dated
  ones were closed on 2026-12-07 with no value. A relaunch waits on the CFTC. Mid-range
  prices were too low while the index rallied in 2026. Three weeks out, the market
  priced against recent moves that then continued, but that rests on 15 weeks of one
  rally. Ornn's terms forbid collecting its index automatically.
- **Earnings-call mention markets (section 15): YES is overpriced, but the edge is fading.**
  On tradable quotes before 535 calls, YES settled about 5 points below the ask. Buying NO
  at the bid netted +0.4c to +0.6c per contract after fees, with intervals that include zero.
  It made +2.2c to +2.9c in the first half of the dates and −1.1c to −2.0c in the second.
  "It was said last quarter" adds nothing to the price. Makers who sold YES earned +3.5c per
  contract overall, but lost about 2c on calls since late June (section 16).
- **Earnings press releases are the best lead there (section 17).** Words missing from the 8-K
  release settle YES less often than priced. Buying NO on them 5 minutes after the release
  netted +3.0c [+1.1, +4.9] on fresh quotes, but only +1.1c [−1.3, +3.8] since July. The rule was picked after
  seeing results, so it's in a locked forward test (Gate 2): calls from 2027-01-12 to
  05-31, scored once in June 2027.
- **Only the earnings edges faded in 2026 (section 18).** They went at about the same time for old
  and newly listed companies, so it's the calendar rather than company age. The gas leads didn't
  fade. Across families, our data can't separate age from calendar.
- **Other mention markets (section 19): only White House press briefings show an edge after
  fees.** Buying NO an hour before netted +9.1c [+5.5, +13.0] over 31 briefings. A locked forward test
  (Gate 3) needs 25 new briefings by the end of 2027; at the recent pace that's unlikely. Only 4 of those
  were since July, and one briefing market is open now. YES is overpriced against the ask in most families, but fees and
  spread take it. Most families have been shelved since mid-November. News shows and business
  events faded; whether that follows age or the calendar is still unsettled.
- **Makers since July (section 20): no family-wide maker rule makes money.** Selling YES or selling
  longshots is about break-even in weather, gas, TSA, the census and mentions, and fee type barely matters
  (one maker-fee series). The one consistent cell: weather makers buying YES above 90c made about 1.5c a
  contract on 120 of 129 days, on small fills. It's now a locked forward test (Gate 4: 30 days from
  2027-01-01, scored from about February 1).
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

## 7. AAA gas prices: data, calibration, wholesale lags (`gas_history.py`, `eia.py`, `gas_calibration.py`, `gas_wholesale.py`)

No model and no trading backtest yet.

### Data

| Series | Settled markets | Dates covered | Hourly candles |
|---|---|---|---|
| KXAAAGASD (daily) | 4,764 | 268: 2026-03-26 to 2026-12-18, none missing | 60,304 |
| KXAAAGASW (weekly, Mondays) | 1,138 | 52: 2025-12-22 to 2026-12-14 | 99,272 |
| KXAAAGASM (month-end) | 363 | 12: 2025-12-31 to 2026-11-30 | 127,070 |

- **The daily series has under 9 months of settled markets** in the
  12-month window. Before 2026-03-26 we only have weekly and month-end
  values.
- **Contract:** every market pays YES if AAA's US regular average is
  *strictly greater than* $X on the date in the rules. They are "above $X"
  ladders, not brackets. Trading stops at 23:59 ET the night before, so
  the day's AAA value isn't known while the market trades.
- **Settled AAA values** are in `data/gas/aaa_daily.csv`: 285 dates, 284
  with a value. No saved value contradicts the results.
  - 2026-03-23 has no value: Kalshi recorded "Yes"/"No" instead. The
    results put it above $3.95 and at most $3.96.
  - 2026-07-13 has two: the daily market settled on 3.8720 and the weekly
    on 3.8760. We keep the daily one.
- **Wholesale prices (EIA):** EIA has **no RBOB spot price for NY Harbor
  or the Gulf Coast**. We use its *conventional* regular gasoline spot for
  both hubs, plus WTI. Los Angeles RBOB, the only RBOB spot series, is an
  extra. EIA releases
  these daily prices only once a week, on Wednesday afternoons, so the
  newest one is 1 to 10 days old (see section 8).

### Calibration

**Setup:** as for weather (YES ask, 10c buckets), with snapshot times fixed
in advance to fit each series. Contracts on one date share one outcome, so
intervals resample whole dates. Gap = settled YES rate minus average ask, in
points.

| Ask bucket | Daily: n | Avg ask | Settled YES | Gap [95% CI] | Weekly: n | Gap [95% CI] |
|---|---|---|---|---|---|---|
| 0–10c | 5,296 | 2.3c | 0.5% | −1.8 [−2.1, −1.5] | 914 | −1.0 [−2.1, +0.5] |
| 10–20c | 522 | 13.9c | 5.8% | −8.2 [−10.5, −5.5] | 130 | −6.8 [−11.2, −1.7] |
| 20–30c | 326 | 24.0c | 11.0% | −12.9 [−16.6, −8.8] | 74 | −7.8 [−16.2, +0.8] |
| 30–40c | 251 | 34.3c | 25.5% | −8.8 [−15.3, −1.9] | 47 | −15.2 [−26.4, −2.5] |
| 40–50c | 221 | 44.4c | 32.6% | −11.8 [−19.3, −4.3] | 46 | −15.6 [−29.5, −1.4] |
| 50–60c | 192 | 54.8c | 37.5% | −17.3 [−25.2, −9.2] | 47 | −26.8 [−38.0, −14.9] |
| 60–70c | 212 | 64.6c | 46.2% | −18.4 [−26.1, −10.2] | 41 | −12.8 [−29.5, +3.4] |
| 70–80c | 261 | 74.9c | 65.1% | −9.8 [−16.8, −3.2] | 58 | −13.8 [−29.3, +0.6] |
| 80–90c | 436 | 85.1c | 74.5% | −10.6 [−16.6, −4.7] | 76 | −14.8 [−26.3, −4.2] |
| 90–100c | 1,728 | 96.7c | 89.5% | −7.3 [−10.7, −4.0] | 237 | −3.1 [−8.0, +1.1] |

All snapshots are pooled here. Monthly has only 12 settlement dates, too few
to read; its numbers are in the CSV.

**Asks are too high at every price, but much of that is the spread.** Early
daily books were very wide. Before 2026-08-08 the average spread at D-1 10:00
was 28c (median 9c); since then it's 3c (median 1c).

**Quote check** (added after seeing the table above, so exploratory): only
quotes with a midpoint of 10–90c and a spread of 5c or less. A settled rate
below the *bid* is what a NO buyer would need, before fees.

| Series, snapshot | n | Dates | Avg bid / ask | Settled YES | YES − bid [95% CI] |
|---|---|---|---|---|---|
| Daily D-1 10:00 | 426 | 188 | 48.8 / 51.2 | 46.2% | −2.5 [−7.7, +2.6] |
| Daily D-1 16:00 | 502 | 222 | 48.9 / 51.2 | 48.6% | −0.3 [−4.8, +4.2] |
| Daily D-1 22:00 | 372 | 212 | 47.4 / 49.9 | 42.5% | −5.0 [−9.4, −0.6] |
| Weekly D-6 12:00 | 170 | 43 | 46.1 / 48.3 | 38.2% | −7.9 [−17.4, +2.0] |
| Weekly D-4 12:00 | 125 | 43 | 47.3 / 49.5 | 32.8% | −14.5 [−24.4, −4.0] |
| Weekly D-1 12:00 | 65 | 35 | 41.7 / 44.4 | 43.1% | +1.4 [−8.7, +11.0] |

- **Daily, 10:00 and 16:00:** tight quotes are consistent with fair prices.
- **Lead 1, daily at 22:00:** prices look too timid at the ends. With a
  midpoint of 10–30c, YES won 7.2% against a 14.9c bid (−7.6
  [−11.2, −3.9]), and the gap appears both before 2026-08-08 (−7.1) and
  after (−8.6). The overall tight-quote gap is not stable: −8.0 before,
  −0.8 after.
- **Lead 2, weekly on Thursdays (D-4):** YES won far less often than the
  bid, in both halves (−16.2 and −11.2; the second interval includes zero).
  That's only 43 weeks, and AAA fell on 169 of 267 days in this sample, which by
  itself makes "above $X" contracts lose.
- **Neither lead is an established edge.** We picked them out of dozens of
  cells after seeing the results, and fees and depth aren't included.

### AAA's daily change vs earlier wholesale changes

**Setup:** 267 AAA daily changes, 2026-03-27 to 2026-12-18. AAA's change on
day D is compared with the wholesale move over the k days ending on D-1
(weekends carry Friday's price). WTI is converted to $/gal. Intervals are
from a 14-day block bootstrap.

Correlation with AAA's daily change:

| Wholesale move over the previous | NY Harbor | Gulf Coast | WTI | LA RBOB |
|---|---|---|---|---|
| 1 day | +0.11 [−0.02, +0.21] | +0.13 | +0.13 | +0.07 |
| 2 days | +0.28 [+0.11, +0.41] | +0.30 | +0.29 | +0.22 |
| 3 days | +0.39 [+0.22, +0.52] | +0.40 | +0.38 | +0.31 |
| 5 days | +0.48 [+0.32, +0.59] | +0.49 | +0.45 | +0.36 |
| 7 days | +0.57 [+0.43, +0.65] | +0.56 | +0.52 | +0.41 |
| 10 days | +0.62 [+0.42, +0.75] | +0.59 | +0.62 | +0.46 |
| 14 days | +0.63 [+0.47, +0.74] | +0.61 | +0.58 | +0.52 |

- **AAA follows wholesale slowly.** The latest day's move says almost
  nothing. The strongest single days are 2 and 3 days back (about +0.25 to
  +0.29 for NY Harbor, Gulf Coast and WTI), and the effect then fades over about two weeks.
- **Size:** with all 14 daily lags fitted together, a 1c move in NY Harbor
  goes with about 0.63c at the pump over two weeks (Gulf Coast 0.54c, WTI
  0.67c), at most about 0.07c to 0.08c on any one day.
- **AAA's own momentum is the stronger signal.** Yesterday's AAA change
  alone correlates +0.77 [+0.69, +0.82] with today's. Adjusted R²: own
  change 0.59, NY Harbor lags 0.43, both 0.66 (0.65 with Gulf Coast or WTI).
  So wholesale adds a little, measured in-sample.
- **Rises may pass through faster than falls:** for a 7-day NY Harbor move,
  0.090c per 1c when it rose and 0.030c when it fell. No interval was
  computed, so treat it as a hint.
- **Limits:** this is one volatile 9-month period (weekly AAA values ran from $2.80 in
  January to $4.52 in May), and correlation with AAA isn't an edge: the
  market can see both AAA's momentum and wholesale prices.

## 8. Walk-forward model vs the market, AAA daily markets (`gas_model.py`)

**Setup:** KXAAAGASD, the same three snapshots as section 7. The model
settings and the gate were committed before the first run.

- **Information used:** AAA prints up to D-1, counted only once Kalshi had
  settled a market on them, and EIA prices published by the snapshot.
- **When EIA publishes:** archived copies of EIA's price page show weekly
  releases, on Wednesdays (Thursdays in some holiday weeks), between about noon and
  14:30 ET. We count them from 16:00 ET. After 2026-10-21 the same schedule is
  assumed. The newest price was 1 to 10 days old at the snapshots, 4.7 on average. Archived
  prices match today's data except for one Gulf Coast day (07-20, revised
  from 3.359 to 3.40).
- **Forecast:** AAA's next change, from its last two daily changes plus the
  published part of the NY Harbor / Gulf Coast move over the previous 7 days
  and the 7 before that. Refitted each day on earlier days only.
- **Probability:** the spread of the model's own last 60 out-of-sample
  errors around its forecast.
- **Market:** the bid/ask midpoint. The main set is contracts with a spread
  of 10c or less.
- **Scored:** 2026-05-18 to 2026-12-18, 215 dates. Brier and log loss are
  per contract, averaged within each date. Intervals resample whole dates.
  At 10:00, 18 dates are skipped because D-1's value wasn't settled yet.

**Model vs market** (main set; lower is better; difference is model minus
market):

| Snapshot | Contracts | Brier model | Brier market | Diff [95% CI] | Log loss model | Log loss market | Diff [95% CI] |
|---|---|---|---|---|---|---|---|
| D-1 10:00 | 3,075 | 0.065 | 0.037 | +0.027 [+0.021, +0.034] | 0.225 | 0.130 | +0.095 [+0.075, +0.117] |
| D-1 16:00 | 3,294 | 0.083 | 0.029 | +0.055 [+0.047, +0.063] | 0.280 | 0.101 | +0.179 [+0.155, +0.206] |
| D-1 22:00 | 3,544 | 0.077 | 0.019 | +0.058 [+0.051, +0.066] | 0.262 | 0.069 | +0.192 [+0.167, +0.224] |
| **All** | 9,913 | **0.076** | **0.028** | **+0.048 [+0.041, +0.055]** | **0.257** | **0.099** | **+0.158 [+0.136, +0.182]** |

- **Gate failed, so no trading backtest.** The market is more accurate at
  every snapshot, and no interval comes near zero. Including wide-spread
  quotes gives the same answer (Brier +0.047, log loss +0.157).
- **Wholesale prices added nothing at EIA's publishing speed.** Momentum
  alone scores the same or slightly better (Brier 0.074 vs 0.076). The small
  in-sample gain in section 7 used prices that weren't public yet.
- **The model does have skill, just not enough.** Its average miss is 0.86c
  to 0.88c, against about 1.5c for assuming no change.
- **The market learns during the day** (checked after the result). The
  midpoint-implied forecast misses by 0.58c at 10:00, 0.32c at 16:00 and
  0.23c at 22:00. The model stays at about 0.87c because it gets almost no
  new information. Traders seem to have a fresher view of pump or wholesale
  prices than these inputs; we don't know what it is.

## 9. Locked forward test of the two gas leads (`gas_leads.py`)

**Rules locked 2026-12-18.** Only markets with a settlement date from
2026-12-19 on count.

| | Lead 1: daily, 22:00 ET the night before | Lead 2: weekly, Thursday 12:00 ET |
|---|---|---|
| Contracts | midpoint from 10c up to 30c, with a bid | midpoint from 10c up to 90c, with a bid, spread 5c or less |
| Paper trade | 1 NO at 1 − bid, held to settlement | same |
| Scored after | 90 settlement dates with a trade | 26 settlement dates with a trade |

- **Pass:** mean P&L per contract, net of the $0.0001-rounded fee, has a
  97.5% interval above zero (97.5% because there are two leads). Otherwise
  the lead fails.
- **One look only:** the script shows nothing but a date count until the
  target is reached, and later dates don't change the verdict.
- **Timing:** lead 1 can't finish before mid-March 2027, or lead 2 before mid-June
  2027. Kalshi keeps the price history, so nothing has to run in
  the meantime.
- **Expectation:** section 8 doesn't rule the leads out, but it shows that
  the 22:00 daily price is very accurate overall.

## 10. Scouting every Kalshi series (`series_scan.py`, `series_report.py`, `scout_calibration.py`, `scout_rank.py`)

Run 2026-12-19. Market data and metadata only: no forecast model and no
trading backtest.

### Census

Kalshi lists **18,226 series**. **5,711** had at least one market settle from
2026-06-19 to 2026-12-19, for 14.5 million settled markets (parlays
excluded).

| Category | Active series | Settled markets | Median daily volume | Median open spread |
|---|---|---|---|---|
| Sports | 2,217 | 3,078,328 | 14,921 | 3.0c |
| Elections | 877 | 27,354 | 464 | 4.5c |
| Financials | 592 | 755,766 | 392 | 8.0c |
| Politics | 541 | 7,636 | 267 | 6.0c |
| Economics | 349 | 77,898 | 374 | 5.0c |
| Entertainment | 308 | 41,860 | 776 | 4.0c |
| Mentions | 278 | 24,212 | 2,552 | 9.0c |
| Climate and Weather | 236 | 247,313 | 536 | 5.8c |
| Science and Technology | 137 | 8,844 | 443 | 5.0c |
| Crypto | 104 | 9,414,094 | 997 | 4.0c |
| Commodities | 68 | 840,281 | 1,212 | 4.5c |
| Companies | 4 | 7 | 320 | 9.0c |

The row for each series, with its settlement sources, listing frequency and
predictability flag, is in `data/series_scan/series_summary.csv`.

- **Daily volume is an estimate.** Listings give only lifetime volume, so each
  settled market's volume is spread evenly over the days it was open. The
  table shows the median series in each category.
- **Open spread** is one snapshot of two-sided quotes (2026-12-19, about
  18:40 ET). A second column, `spread_hist`, samples past daily closes from
  each series' busiest markets, so it flatters them. 385 active series have
  neither.
- **Kalshi's metadata isn't reliable.** Some series name an obviously wrong
  source (a few inflation comparisons list "San Francisco Unified School
  District"). Read each market's rules.

### Shortlist

253 series are flagged as partly predictable from free public data: 196 in
the 20 shortlisted candidates and 57 others (mortgage rates, national AAA gas,
CPI components and so on, with the reason for each). The flags come from
reading titles, sources and a sample of rules, so some will have been missed.

The 20 were fixed from rules, volume and spreads before any calibration was
run. Sibling series with the same rules count as one candidate.

### Calibration

**Setup:** up to about 600 settled markets per candidate (6,514 in all). YES
asks are taken halfway through each event, three quarters of the way, and
1 hour before its scheduled end. Intervals resample whole settlement dates.
"Tradable" means a 10–90c midpoint and a spread of 10c or less.

- **No candidate shows an established bias.** Across all candidates, asks are
  too high, but most of that is wide spreads: only 1,237 of 11,606
  contract-snapshots were tradable.
- **On tradable quotes, every result whose interval excludes zero rests on 5 or
  fewer settlement dates.** With 20 candidates, several snapshots and both
  sides of the quote, some would appear by chance.
- **By the last hour, little is left.** Nine candidates had no tradable quote
  at all 1 hour before the end. Where the number is public by then, the market
  has usually priced it or the book is empty.

Ranking (score out of 9: public data 0–3, late tradable quotes 0–3, settlement
pace 0–2, low attention 0–1). **The scoring was written after seeing the
calibration, so it organises judgement; it isn't a test.** Late tradable =
tradable quotes at the last two snapshots / dates that had one. Gap = settled
YES minus ask, in points, on all tradable quotes.

| Rank | Candidate | Events | Vol/day | Open spread | Late tradable | Gap vs ask [95% CI] | Score |
|---|---|---|---|---|---|---|---|
| 1 | TSA weekly average | 25 | 1,865 | 4c | 47 / 23 | −6.6 [−24.3, +8.9] | 8 |
| 2 | TSA daily count | 70 | 1,707 | 6c | 72 / 26 | −2.1 [−17.1, +12.3] | 7 |
| 3 | City monthly rain (36 series) | 106 | 422 | 4c | 67 / 9 | −4.7 [−14.6, +3.3] | 7 |
| 4 | OpenRouter token totals | 20 | 4,957 | 8c | 17 / 9 | −6.2 [−23.7, +11.7] | 7 |
| 5 | ERCOT weekly power (3 hubs) | 27 | 440 | 9c | 10 / 7 | −8.9 [−32.2, +18.1] | 7 |
| 6 | New Jersey weekly gas | 16 | 1,537 | 19c | 16 / 6 | +11.7 [−14.9, +32.6] | 7 |
| 7 | Treasury cash balance | 10 | 301 | 4.5c | 8 / 5 | −22.6 [−41.5, −8.9], 5 dates | 7 |
| 8 | Gasoline CPI | 6 | 1,343 | 6c | 9 / 4 | −41.0 [−64.4, +1.2] | 7 |
| 9 | Tornado count | 3 | 788 | 6c | 5 / 3 | −23.0 [−37.3, +2.7] | 7 |
| 10 | Chicken wing price | 3 | 563 | 7c | 3 / 1 | 1 date only | 7 |
| 11 | PJM weekly power (3 hubs) | 24 | 290 | 10c | 14 / 5 | −11.1 [−25.9, +10.8] | 6 |
| 12 | OpenRouter open-weight share | 8 | 543 | 11.5c | 4 / 2 | −35.9 [−56.0, −20.7], 3 dates | 6 |
| 13 | Zillow home values (16 series) | 16 | 1,018 | 11c | 42 / 1 | −48.4, 1 date only | 6 |
| 14 | State gas daily change (50) | 1,740 | 262 | 2c | 38 / 11 | −4.2 [−9.7, +0.6] | 5 |
| 15 | MISO weekly power | 8 | 361 | 10c | 2 / 2 | −10.4 [−27.3, +15.8] | 5 |
| 16 | SPR level | 24 | 2,422 | 10c | 0 / 0 | +1.1 [−32.5, +25.6] | 5 |
| 17 | ERCOT daily peak load | 112 | 11,574 | – | 6 / 2 | −7.5 [−20.4, +5.4] | 4 |
| – | Vercel open-weight share | 74 | 21,053 | not listed | 49 / 18 | −2.9 [−17.0, +9.9] | 7 |
| – | State gas level (50) | 2,629 | 16,248 | not listed | 54 / 14 | −3.2 [−13.7, +3.9] | 7 |
| – | Vercel lab shares (11) | 410 | 6,158 | not listed | 77 / 24 | −4.8 [−19.6, +10.9] | 6 |

Events are all those settled in the window. For series with many markets, the
calibration uses a sample.

**What we learned about specific ideas:**

- **SPR level:** the number may be predictable, but there was no tradable quote
  in the second half of any of 24 weeks. Not worth pursuing at current
  liquidity.
- **State gas:** the old "above $X" series settled for the last time in
  mid-November. Their replacements, on the daily *change*, can still be open
  after AAA's stated 3 AM ET update. But they trade about 260 contracts a day
  per state, and in the two states checked the final-hour quotes were
  mostly near 7c bid / 96c ask.
- **Zillow:** all 100 tradable quotes were on strikes that settled NO, but all
  in one month, so this is one event. Prices moved well before Zillow's monthly
  data update. Section 11 has the timeline.
- **Vercel:** in the six series checked, no new event has opened since
  2026-12-14. Revisit if Kalshi lists them again; Vercel offers a free daily
  CSV export.

### Recommended next three

These follow the ranking with two changes: the two TSA candidates are one
project, and city rain is skipped. Rain depends on the forecast for the rest
of the month, and public forecasts lost to the NYC temperature market
(sections 5 and 6).

1. **TSA counts, weekly and daily (KXTSAW, KXTSAD).** The best evidence base:
   95 settled events and tradable late quotes on most dates. TSA says it
   updates its page Monday to Friday by 9 a.m., so about four of the week's
   seven days should be public when the weekly market closes on Sunday night. *Test:* does
   a day-of-week and holiday model for the missing days beat the price?
   *Risk:* it's an obvious model, and prices look fair so far.
2. **OpenRouter token totals (KXTOKENUSE weekly, KXTOKENUSEM monthly).** The most
   complete public data: daily totals by UTC day since 2025-01-01, and the
   week's last UTC day ends 5 hours before trading does. *Test:* at the
   Saturday snapshot, does the sum so far plus a simple forecast for the rest
   beat the price? *First check:* that the API's totals reproduce Kalshi's settled
   values. *Risks:* only 20 events, about 5,000 contracts a day, and no
   tradable quotes in the last hour. The API needs an OpenRouter key.
3. **ERCOT weekly power averages (KXERCOTHOUW, NORTHW, WESTW).** The settlement
   number is a plain average of 15-minute prices ERCOT posts during the
   week, so most of it can be calculated before the close. *Test:* at the three-quarter
   point, compare the average so far plus a range for the remaining hours
   with the price. *Risk:* liquidity. Only 10 late tradable quotes in 9 weeks,
   so it may be predictable but not tradable.

**Runner-up:** Treasury cash balance. Daily statements cover all but the last
business day, but most weeks traded under 10,000 contracts and books were
often empty.

Each needs the same gate as before: fix the model and rules first, and run a
trading backtest only if the model beats the market's own price.

## 11. When do Zillow's numbers get out? (`zillow_logger.py`)

Checked 2026-12-19, on the one month we have: the November 2026 values, 167
settled markets in 16 series.

| When (ET) | What happened |
|---|---|
| Dec 7, 8:00 AM | Zillow's press release gives the November national value and a table of about 50 metros |
| Dec 7 to 11 | 23 hourly price moves of 15c or more on tight quotes, against 1 in the two weeks before |
| Dec 12, midnight to 8 AM | 10 such moves in 7 series. 398,000 contracts that day, about 9 times the average of the five days before |
| Dec 15, about 9:10 PM | Timestamp on the public CSV files |
| Dec 16 | Zillow's stated monthly update |
| Dec 17, about 8 AM | Markets closed |

**What was published on the night of Dec 11 to 12 is unknown.** The home-values pages on
zillow.com are the main suspect, because they show city-level values and Kalshi's
contract terms name them as a source. We have no evidence of when they changed.

**Where the December numbers could appear before January 16:**

| Place | Status | Limits |
|---|---|---|
| [Zillow press releases](https://zillow.mediaroom.com/press-releases) and the market report on Zillow Research | **Confirmed early.** Next one "expected" January 6. The last four came out Sep 8, Oct 6, Nov 5 and Dec 7 | Metro areas, all home types, not seasonally adjusted. Kalshi's markets use *cities* (or the US) and one home type, so this is a strong hint, not the settlement number |
| Home-values pages on zillow.com (city pages, "Data through ...") | **Suspected**, December 12 | They refuse automated requests, so check by hand |
| CSV files on `files.zillowstatic.com` (city, single-family) | **Confirmed slightly early:** the evening of the 15th | Only the latest timestamp is visible; an earlier upload can't be ruled out |
| Zillow's data API (Bridge) | Possible, untested | Needs approved access; only "updated monthly" is stated |
| Zillow's home value forecast post | Possible, date not checked | Mostly national and metro |
| News rewrites of the press release | One day later (Dec 8) | National value only in the one checked |
| FRED | **Not early:** December 17 | National only |

**Price recording:** `zillow_logger.py` has saved quotes and full order books for every
open Zillow-settled market (702 on the first run) every 15 minutes since 2026-12-19. It runs as the
task `KalshiWeatherZillowLogger` and writes to `data/live/zillow`, which the hourly backup covers.
It records only while the laptop is awake and logged in, so check `runs.csv` for gaps.
The window that matters is **January 6 to 17**.

**January 2027 release:** two scheduled tasks (`scripts/install_zillow_burst_task.ps1`), both
rehearsed 2026-12-20:

- **`zillow_burst.py`, 6 PM ET January 5 to noon January 6:** the same quotes and books every
  minute, plus a check for the press release every 2 minutes. Output:
  `data/live/zillow_burst/2027-01-06`. After a forced stop it was running again within 5 minutes.
- **`zillow_sources.py`, 6 PM ET January 5 to noon January 18,** every 5 minutes:
  - the header and timestamp of 20 Zillow ZHVI files for the markets' regions and home types. Any
    change is logged with the time we first saw it, and that file's rows for the markets' regions are
    saved.
  - Bing News searches for Zillow home-value stories (GDELT too, but it usually refuses us).
  Output: `data/live/zillow_sources/2027-01`.

**Not covered:** zillow.com's home-value pages, the Zillow Research data page and its blog all refuse
automated requests (HTTP 403), and Google News forbids them. Check those by hand.

**Timing to keep in mind:** in December the press release (Dec 7) came *before* the big price move
(Dec 12). The move fell between the release and the data files (Dec 15 to 16), so it probably
reflects city-level numbers appearing somewhere in between. In January the same gap would be
around January 7 to 15, which only the 15-minute recorder and the source watch cover.

- **Publication time:** use the time PR Newswire prints on the release (to the minute). Our own
  first sighting can be later, because the pages we read are cached: up to about 2 minutes on PR
  Newswire's full list, 10 on Zillow's feed and over 25 on PR Newswire's Zillow page.
- **Expect about 8:00 AM ET:** the December 7 report was stamped 8:00.

## 12. TSA model vs. the market (`tsa_model.py`)

**Result: the model loses to the market price at every snapshot. Both gates
fail, so no trading backtest was run.**

**Model:** a day's count is forecast from the same weekday last week and the
matching day last year, with holidays matched to holidays. The weekly average
combines counts already public with forecasts for the rest. Probabilities come
from the model's own past errors. Nothing is fitted to prices. The full rules are in the
file's docstring, which was locked by SHA-256 (`data/tsa/lock.json`) before any
price was compared with a result. The only earlier look was at 2023 forecast error,
before the test window, and nothing was tuned.

**Data:** TSA's daily counts, and every settled market from January 2024 to
2026-12-17: 153 weekly and 70 daily events. Main set: spread of 10c or less.
Positive differences mean the model is worse.

| Market | Snapshots | Contracts | Weeks | Market Brier | Model minus market, Brier | Model minus market, log loss |
|---|---|---|---|---|---|---|
| Weekly (KXTSAW) | 14: 1 PM and 9 PM ET, Mon to Sun | 19,148 | 153 | 0.050 | +0.017 [+0.007, +0.030] | +0.067 [+0.020, +0.141] |
| Daily (KXTSAD) | 4: 1, 5 and 9 PM, then 6 AM | 1,998 | 11 | 0.052 | +0.026 [+0.010, +0.040] | +0.081 [+0.023, +0.142] |

- **Every one of the 18 snapshots favours the market** on both scores. For 12 of
  the 18, the Brier interval excludes zero.
- **The gap is widest late in the week,** when most of the answer is public:
  +0.005 on Monday afternoon, +0.025 on Sunday night.
- **Using only last week or only last year** also loses.
- **It loses in all three years,** and in holiday and normal weeks alike.

Checks made after seeing the result:

- **Where they disagree by 10c or more, the market is right.** Weekly, model higher:
  market 24%, model 48%, settled YES 24%. Model lower: market 75%, model 50%,
  settled YES 71%, which is about a point below the bid, before fees.
- **The model adds little to the price.** Giving it 10% or 20% weight improves
  Brier by at most 0.0006, and every interval includes zero.
- **A few weeks matter a lot, but don't explain it.** The week ending
  2025-01-12 is 21% of the weekly loss. Without the 8 worst weeks (a choice that favours
  the model) it still loses by 0.008 [+0.002, +0.015].

Caveats: the model assumes each count is known at noon on the next working
day, or when Kalshi first settled on it if later, so traders sometimes had it hours
sooner. TSA has since revised some older counts, and the model
sees today's version. The daily market has only 11 weeks of history.

**Conclusion:** drop the simple TSA idea. Beating this price needs something the
market lacks, such as live flight cancellations or airline schedules, and
traders may already use those.

## 13. GPU compute rental markets, Ornn index (`gpu_history.py`, `gpu_analysis.py`)

Run 2026-12-20. Market data and Kalshi settlements only: no model and no trading backtest.

### Status: closed

**No GPU market is open or scheduled** in any of the 49 Ornn-settled series (DDR5 memory
and token prices included). 41 markets are closed but unsettled (40 KXA100MON, 1 KXH200W).
Press reports say Kalshi removed the compute markets in August under CFTC scrutiny and
plans a staged return once the CFTC decides, expected early 2027. On 2026-12-07 every
long-dated market (MS months to 2027, the yearly MAX) closed with result `scalar` and no
`expiration_value`: 611 markets. Ornn also settles Polymarket's GPU contracts and ICE's
planned futures.

### Series and data

Five chips (A100 SXM4, H100 SXM, H200, B200, RTX 5090). Settled markets from 2026-03-01:

| Kind | Series | Contract (from `rules_primary`) | Settled | Median daily volume | Median spread |
|---|---|---|---|---|---|
| W, weekly | KX…W | one strike, "Price to Beat" = the last settled value; Friday 21:00 UTC | 2026-03-27 to 09-04, 23–24 weeks per chip | 26–136 | 9–17c |
| WS, weekly | KX…WS | "above $X" ladder, value at 4 PM ET Friday, listed about 6 weeks ahead | 2026-06-19 to 10-09, 15–17 weeks | 3,300–6,500 | 1c |
| MON, month-end | KX…MON | ladder, value on the month's last day | Mar to Aug, 5–6 months | 41–1,044 | 4–23c |
| MS, monthly average | KX…MS | ladder on the **mean of hourly values** over the month | Jun/Jul to Nov; later months closed `scalar` | 56–813 | 1–2c |
| Q, MAX | KX…Q, KX…MAX | "above $X **by** date". This is one-touch: YES settles early on the day the index first reaches the strike | Q: 2026-06-30. MAX: 2026-12-31, closed early | 0–6,000 | 1–86c |

Plus series with no markets yet: B100MS, RTX PRO 6000 W/MON, and four test series. Data:
`data/gpu/`: 36 series requested, 30 with markets, 2,978 markets, hourly candles. 40 markets
have no candles.

- **Index names differ between generations** ("H100 SXM compute per hour" in W/MON/Q/MAX,
  "NVIDIA H100 compute per hour" in WS/MS). On the 36 Fridays where W and WS both settled,
  the values agree to half a cent, so we treat them as one index.
- **Rules quirks:** one KXA100MON event says "value of h compute per hour" (a typo).
  Strikes like 0.283 appear as "$0.28" in the subtitle, so `floor_strike` is the strike to
  use. MAX/Q YES markets each record the value on the day they were hit, not one shared
  value.

### Is Ornn's history free?

**Partly, but we can't use it.** Ornn's free API (no key) returns daily values for the
trailing 3 months. Full history and hourly values (which the MS contracts average) need a
paid plan: Traders $750/month (hourly) or Financiers $1,250/month (daily only). Its
[Terms of Use](https://data.ornn.com/terms) (§3(6), §6A) forbid automated or scheduled
calls, storing responses as a time series, and using the data to "evaluate or ground any
machine learning or artificial intelligence system". So we never call it, and the index
history here comes from **Kalshi's `expiration_value`**: weekly Friday values from
2026-03-27 to 10-09 (28–29 per chip) and month-ends. Ornn's methodology: a volume-weighted,
winsorized mean of executed on-demand rental prices over each hour, from undisclosed
providers. Ornn generally doesn't revise past values. A100's Friday value went from 0.96 to
0.92, H100 1.76 to 2.79, H200 2.58 to 5.70, B200 4.77 to 7.46, RTX 5090 0.49 to 0.61.

### Calibration

`scout_calibration.analyse` unchanged (early = halfway through the event, late = 3/4,
final = 1 h before the end; tradable = midpoint 10–90c and spread ≤ 10c; intervals
resample settlement dates). `scalar` markets dropped.

| Group | Tradable quotes | Dates | Avg ask | Settled YES | Gap vs ask [95% CI] | Gap vs bid |
|---|---|---|---|---|---|---|
| Weekly (W+WS), all snapshots | 470 | 27 | 50.3c | 60.4% | +10.1 [+3.6, +15.5] | +13.8 [+7.1, +19.6] |
| Weekly, early | 277 | 25 | 49.9c | 61.0% | +11.1 [+4.8, +16.6] | +14.9 |
| Weekly, final | 26 | 9 | 48.9c | 38.5% | −10.4 [−20.7, +3.8] | −4.1 |
| Month-end (MON) | 238 | 4 | 56.6c | 76.5% | +19.9 [+4.1, +43.2] | +25.6 |
| Monthly average (MS) | 97 | 6 | 52.0c | 63.9% | +11.9 [+6.6, +14.9] | +16.2 |
| By (Q, MAX) | 20 | 1 | 55.2c | 85.0% | one date only | |

- **Mid-range YES won more often than the ask implied, in every group.** Weekly quotes are
  the only ones on enough dates to read (27), and the gap is about +10 points.
- **This is the 2026 rally, not an established edge.** Every contract is "above $X", and the
  index rose in four of five chips over the window. That makes "above" win, like AAA's fall
  made gas contracts lose (section 7). Ornn's public page on 2026-12-19 showed every chip
  down 6–22% over 30 days, after the markets had closed. A "buy YES" rule fitted to 2026
  would have bet on the trend continuing.
- **Under 10c, the usual longshot bias:** weekly −1.6 [−2.6, −0.2], MS −1.7 [−3.1, −0.9].
- **By the final hour, few quotes are left:** 26 tradable weekly quotes, none in MON or MS.

### Drift: does the index trend, and does the market price it?

Fixed before the run (`gpu_analysis.py` docstring), on Kalshi's settled Friday values:

| Test | Result |
|---|---|
| Mean weekly change, 5 chips pooled (133 weeks, 28 dates) | +1.5% [−1.1, +4.0]. Mean absolute change 7.6% (SD 7–15% by chip) |
| This week's change on last week's (125 pairs) | correlation +0.27 [−0.00, +0.47] |
| … by chip | H100 +0.53, RTX 5090 +0.59, B200 +0.40, A100 −0.11, H200 −0.26 |
| … by half (checked after) | Mar–Jun +0.42, Jul–Oct −0.07 |

**Momentum: weak and not stable.** Positive overall, but its interval touches zero, two
chips go the other way, and it disappears after June.

**Market vs drift (WS ladders).** The market's median is the strike where YES midpoints
(spread ≤ 20c, made monotone) cross 50%. It's compared with the latest Friday value public
at the snapshot.

| Snapshot | n (weeks) | Weeks ahead | Mean \|market move\| | Mean \|actual move\| | Mean market error [CI] | Error on last week's change [CI] | Market move on last week's change [CI] |
|---|---|---|---|---|---|---|---|
| Early | 64 (15) | 3 | 6.6% | 10.8% | +5.1% [+2.0, +8.1] | +0.45 [+0.12, +0.86] | −0.45 [−0.83, −0.11] |
| Late | 59 (15) | 2 | 5.8% | 9.1% | +3.6% [+1.3, +5.8] | +0.25 [−0.12, +0.65] | +0.09 [−0.34, +0.31] |
| Final | 25 (10) | 1 | 8.8% | 6.2% | −2.1% [−3.7, −0.3] | +0.03 [−0.20, +0.19] | +0.16 [−0.21, +0.51] |

- **The claim holds three weeks out:** the market sat closer to the latest value (6.6%) than
  the index ended up (10.8%).
- **Three weeks out, the market priced against recent moves, and the index kept going.**
  The error rises with last week's change (+0.45). Hint: the early price expected mean
  reversion that didn't come.
- **Not an edge yet.** It's 15 weekly dates in one rally, it rests on WS alone, the late and
  final snapshots don't show it, and the single-strike W markets show nothing similar
  (gaps of −1.5 to +9.1 points, every interval about ±16).
- **Correction after the first run:** the first version compared each snapshot with *last
  week's* value even when that value wasn't public yet, since WS events open about 6 weeks
  ahead. That gave a spurious slope of −1.0. The table uses the value known at the snapshot.

### Leading indicators: public GPU rental prices

Checked 2026-12-20 from each source's own docs and terms. Nothing was scraped or downloaded.

| Source | What's public | History | Terms on automated collection | Usable? |
|---|---|---|---|---|
| Ornn (the settlement index) | daily index, 6 GPUs, free API with no key | 3 months free; full history and hourly paid ($750–1,250/month) | Forbids automated or scheduled access, storing, and AI use (§3(6), §6A) | Only with a paid plan, and its Paid Data Use addendum (not read) would need checking |
| Silicon Data (SDH100RT) | daily H100 rental index | 30 days free; full history $998/month | No storing in a database without consent | Paid only |
| GetDeploying | listed prices, about 105 providers; weekly medians by GPU | Free weekly CSV (CC BY 4.0, trailing year). Paid API ($499/month): weekly since mid-2024, daily since July 2026 | No scraping; the CC licence "does not permit automated access" | One manual CSV download, if you agree. These are list prices, not deals |
| Vast.ai | per-offer marketplace prices (on-demand and bid) via API, free key | none | Bans automated retrieval and building "any index, benchmark … market-data product" | No, without written permission |
| RunPod | list prices in the console | none | Bans "automated or non-human means" | No |
| Shadeform | aggregator API with on-demand and spot prices | none | Bans scripts and building databases | No, without permission |
| Lambda | public list price page | none | Rate-limited crawling may be allowed (from a summary, not verified word for word) | Maybe a slow manual check; read the terms word for word first |
| SF Compute | order book API (public preview) | unknown | No copying of market data; no monitoring "for any benchmarking or competitive purpose" | Ask them |
| Akash Network | open JSON of GPU prices from providers (min / median / weighted average) | on-chain lease history exists in principle | Console terms **not yet read** | Most promising free source; read the terms first |
| Kalshi | full order books once the markets return | candles kept | Read-only market data, as for weather | Yes |

- **No free source both has history and allows collecting it.** The two that measure what
  settles (Ornn, Silicon Data) are paid. The free ones are list prices on other platforms,
  and most of their terms forbid automated collection.
- **Ornn measures executed on-demand deals from undisclosed providers.** Any list-price
  source is a loose proxy for it.

### Plan, with gates (nothing built)

0. **Decisions for you:** (a) whether to ask Ornn (data@ornn.com) about a research licence,
   or pay for history; (b) whether we may read Akash's terms and, if they allow it, use its
   on-chain lease data; (c) whether to download GetDeploying's weekly CSV once, by hand.
1. **Relaunch watch (Kalshi only):** a daily read-only check of the 49 series for new open
   markets, logged to `data/gpu/watch.csv`. No third-party source.
2. **When markets return:** record order books every 15 minutes, as `zillow_logger.py`
   does. Record each new contract's rules too, since generations differ (W vs WS, MON vs MS).
3. **Lock a forward test before looking at new data:** the early-snapshot momentum lead
   (market error rises with last week's change). The rule, the pass mark (97.5% interval
   above zero, net of fees) and the sample (26 new weekly dates) are fixed in advance, as in
   section 9.
4. **Proxy logger, only if 0(b) or 0(c) clears and the terms allow it:** a slow daily
   snapshot of that source alone. It must beat a gate first: does its move predict Ornn's
   next weekly change better than Ornn's own last change?

### Follow-up, 2026-12-20

- **Gate 1 is running:** `gpu_watch.py`, task `KalshiWeatherGpuWatch`
  (`scripts/install_gpu_watch_task.ps1`), daily at 09:25. It checks every Ornn-settled
  series, including new ones, for open or scheduled markets. Output goes to
  `data/live/gpu_watch/` (`runs.csv`, and `ALERT.txt` when something appears). First run:
  49 series, nothing open.
- **Akash terms:** none found. The console's terms page has no text, `akash.network/terms`
  is a 404, the API docs don't mention the gpu-prices endpoint, and the only legal texts are
  a privacy policy (personal data only) and Apache 2.0 for the console's *source code*,
  which doesn't clearly cover the data. Its use is **undetermined**. Ask Akash before
  collecting anything.
- **GetDeploying weekly CSV** (download by hand):
  `https://getdeploying.com/dataset/gpu-prices/weekly.csv`. Save it as
  `data/gpu/sources/getdeploying_weekly_YYYYMMDD.csv`. CC BY 4.0, trailing 53 weeks.
  Columns: gpu_slug, date, billing_type, reservation_months, min/max/median price,
  provider_median_price, provider_count, offering_count. Weeks before 2026-07-30 hold one
  capture each. Attribution: "GetDeploying, GPU rental price history,
  https://getdeploying.com/gpus, CC BY 4.0".
- **Ornn:** you're writing to them yourself.

## 14. Scoping OpenRouter tokens and ERCOT weekly power (metadata only)

Checked 2026-12-20, from each market's rules, Kalshi's public market data, the sources' own
docs, and the scouting candles already saved (`data/scout/`). No source data was collected.

### OpenRouter token totals (KXTOKENUSE weekly, KXTOKENUSEM "monthly")

- **Open now:** KXTOKENUSE-26DEC21 (19 strikes, closes Sunday 23:59 ET) and
  KXTOKENUSEM-26DEC28 (17 strikes). The daily series (KXTOKENUSED) last settled on
  2026-09-11.
- **What settles them:** "the token usage included in OpenRouter's AI Model Rankings" for
  seven **UTC** days, Monday to Sunday, "as observed at 10:00 AM ET" the next Monday. The
  "month" is four such weeks (December 2026 = Nov 30 to Dec 27). Recent values: 250.02T for
  Dec 7–13, 833T for "November" (Nov 2–29).
- **Timing:** the last UTC day ends at 00:00 UTC Monday (19:00 ET Sunday), and trading
  closes at 04:59 UTC, **about 5 hours later**. OpenRouter's data updates continuously, and
  its example shows a day's total about 2 hours after the day ends. So most of the week is
  public well before close, and possibly all of it.
- **Data:** `GET https://openrouter.ai/api/v1/datasets/rankings-daily` gives daily
  totals by UTC day since 2025-01-01, as the top 50 models plus an "other" row. Licence CC BY
  4.0. Limits: 30 requests per minute and 500 per day.
- **Key:** anyone can create one, but OpenRouter's terms (§4.1) say API calls need a
  credit purchase (minimum $5). Whether this endpoint works with no credit is
  **unverified**. Its terms forbid scraping the site (§7 item 5), so the API is the only
  allowed route.
- **Tradable quotes (20 settled events):**

  | Time before close | Tradable quotes | Events with one |
  |---|---|---|
  | 72 h | 27 | 10 of 20 |
  | 24 h (6 of 7 days over) | 10 | 7 |
  | 6 h (last day almost over) | 1 | 1 |
  | 3 h and 1 h (week over) | 0 | 0 |

  Once the answer is public, the book is empty.
- **First check, if you get a key:** do the API's daily totals add up to Kalshi's settled
  values (250.02T, 833T)?

### ERCOT weekly power (KXERCOTHOUW, KXERCOTNORTHW, KXERCOTWESTW)

- **Open now:** the week ending 2026-12-25 for all three hubs, 7 strikes each. Asks are
  6–12c, bids 0–3c, and almost nothing has traded.
- **Settlement: real-time, not day-ahead.** It's the simple average of ERCOT's 15-minute
  real-time Settlement Point Prices (NP6-905-CD) from Friday 5 PM EST to the next Friday
  5 PM EST, first published version, negative prices included, rounded to the cent;
  equality resolves No. The monthly series (…M) work the same way over a calendar month.
- **How much is public before close:** trading closes at 4:59 PM EST Friday, one minute
  before the period ends. ERCOT posts real-time prices every 15 minutes, so at close about
  all but the last interval or two of the week's 672 are known. ERCOT doesn't state the
  posting delay. Earlier in the week, the next day's *day-ahead* hub prices (NP4-190-CD,
  posted once a day) are a public forecast of the rest; ERCOT's pages don't give the clock
  time.
- **Data access:** ERCOT's public API needs a registered account and a subscription key
  (cost not stated on the pages read). Limits: 30 requests per minute and 1,000 files per
  download. The terms forbid accounts registered by bots and limit downloads of the same
  Data Portal report to 3 a year. Yearly historical hub price files exist (NP4-180-ER
  day-ahead, NP6-785-ER real-time).
- **Tradable quotes (27 settled hub-weeks):**

  | Time before close | Two-sided quotes | Tradable | Hub-weeks with one |
  |---|---|---|---|
  | 72 h (~57% of the week known) | 57 | 10 | 10 of 27 |
  | 24 h (~86% known) | 46 | 6 | 6 |
  | 6 h | 41 | 3 | 3 |
  | 1 h | 47 | 1 | 1 |

  Two-sided quotes stay, but with 5–10c spreads around prices near 0 or 100c. These are best
  bid and ask from hourly candles; depth is unknown.

### What this means

- **Both answers are mostly public before the close, and both books mostly go empty or
  wide by then.** The edge, if any, is earlier in the period: Saturday for OpenRouter,
  Tuesday or Wednesday for ERCOT. There, a running total plus a forecast for the rest has
  to beat the price.
- **ERCOT** has the better public forecast (day-ahead prices), but trades least: about
  140–600 contracts a day per hub and 10 tradable quotes in 27 hub-weeks at the 72-hour
  mark. It may be predictable without being tradable.
- **OpenRouter** trades more (about 9,000 contracts a day weekly), but the last tradable
  quote comes about a day before close, and testing needs an OpenRouter key (probably $5).
- **Next step:** for OpenRouter, check that the API totals reproduce Kalshi's settled
  values before any model. `openrouter_check.py --probe` makes one request to see whether a
  free key without credit works. Gate 1 (`--gate1`, rules fixed 2026-12-20 before any API
  call): PASS only if, for every settled event, the API total falls on the same side of
  every strike as Kalshi's value, and the median absolute difference on full-precision
  values is at most 1% (values rounded to whole trillions must agree within 0.5T).
- **OpenRouter is parked (2026-12-20).** We have no key and won't spend money on one, so
  neither `--probe` nor `--gate1` has been run. To revisit: create a key (and buy the
  $5 credit if the probe shows it's needed), run `--probe`, then `--gate1`. The gate's rules
  are already fixed and wait in `openrouter_check.py`.
- **ERCOT is parked (2026-12-20)** because so little trades. To revisit: register for the
  API, download the yearly hub files once by hand, check them against Kalshi's settled
  values, and see whether quotes 2–3 days before close have improved.

## 15. Earnings-call mention markets: Gate 0 (`earnings_history.py`, `earnings_analysis.py`)

Run 2026-12-20. Kalshi data only: no transcripts were collected. All settings in
`earnings_analysis.py`'s docstring were fixed before the first result. One check was added
afterwards and is marked post hoc.

### Data

- **232 series** (KXEARNINGSMENTION*, KXMENTIONEARN*, the misspelled KXEARNIGNSMENTIONJPM, and
  Berkshire's KXBRKEM / KXBRKMENTION). 8,290 settled markets in 599 events, 2025-03-12 to
  2026-12-18, with hourly candles. One event is one company's call; one market is one word.
- **The call time comes from Kalshi's milestones** (`GET /milestones`, type `company_report`,
  `start_date`). Market `close_time` isn't the call time: META's 2026-10-21 markets all closed
  the next morning. We dropped 29 events with no milestone, and 35 whose busiest hour fell
  outside 1 hour before to 6 hours after the stated start (time taken as wrong).
- **Used: 7,304 markets in 535 events, 170 companies.** 150 companies have 2 or more events.
- **The word is `custom_strike.Word`, not the ticker:** `KXEARNINGSMENTIONMETA-26OCT21-WOND` is
  "Muse (3+ times)".

### Liquidity

| Snapshot | Markets quoted | Two-sided | Tradable (mid 10–90c, spread ≤10c) | Events with one | Median spread |
|---|---|---|---|---|---|
| D-1 (24 h before the call) | 5,887 | 5,856 | 4,400 | 500 of 535 | 4c |
| H-1 (1 h before the call) | 7,171 | 7,069 | 5,044 | 531 of 535 | 3c |

Median volume is 4,200 contracts per word and 75,000 per call (13 words per call). 43% of
volume trades before the call starts. These are hourly best bid and ask; depth is unknown.

### Calibration (tradable quotes, intervals resample whole calls)

Gap = settled YES rate minus price, in points. A YES buyer pays the ask; a NO buyer pays
1 − bid, so the NO gap is bid − settled YES. Net deducts the taker fee (rounded to $0.0001).

| Snapshot, group | n | Calls | Ask / bid | Settled YES | YES gap [95% CI] | NO gap [95% CI] | NO net [95% CI] |
|---|---|---|---|---|---|---|---|
| D-1, all | 4,400 | 500 | 53.9 / 49.9 | 48.2% | −5.7 [−7.0, −4.2] | +1.7 [+0.3, +3.1] | +0.4 [−1.0, +1.7] |
| D-1, repeat words | 2,331 | 346 | 53.1 / 49.3 | 46.6% | −6.5 [−8.5, −4.6] | +2.7 [+0.7, +4.7] | +1.3 [−0.6, +3.3] |
| D-1, new words | 867 | 271 | 53.8 / 50.1 | 52.8% | −0.9 [−4.0, +1.9] | −2.7 [−5.5, +0.3] | −4.0 [−6.9, −1.0] |
| D-1, company's first call | 1,202 | 146 | 55.4 / 51.2 | 48.0% | −7.4 [−9.9, −5.0] | +3.2 [+0.7, +5.6] | +1.8 [−0.7, +4.2] |
| H-1, all | 5,044 | 531 | 52.5 / 49.0 | 47.1% | −5.4 [−6.6, −4.1] | +1.9 [+0.6, +3.2] | +0.6 [−0.7, +1.8] |
| H-1, repeat words | 2,721 | 360 | 51.2 / 47.8 | 45.9% | −5.3 [−7.2, −3.6] | +1.9 [+0.1, +3.8] | +0.6 [−1.2, +2.5] |
| H-1, new words | 931 | 293 | 52.7 / 49.4 | 50.3% | −2.4 [−5.3, +0.6] | −0.8 [−3.8, +2.0] | −2.2 [−5.2, +0.7] |
| H-1, company's first call | 1,392 | 166 | 54.8 / 51.0 | 47.3% | −7.4 [−9.7, −5.2] | +3.6 [+1.4, +5.9] | +2.3 [+0.1, +4.6] |
| *Post hoc:* D-1, before 2026-07-29 | 2,151 | 267 | 55.9 / 51.4 | 47.2% | −8.7 | +4.2 | +2.9 [+1.0, +4.8] |
| *Post hoc:* D-1, from 2026-07-29 | 2,249 | 233 | 52.0 / 48.6 | 49.2% | −2.8 | −0.6 | −2.0 [−3.9, −0.1] |
| *Post hoc:* H-1, before 2026-07-16 | 2,522 | 279 | 53.3 / 49.6 | 46.0% | −7.3 | +3.6 | +2.2 [+0.5, +4.1] |
| *Post hoc:* H-1, from 2026-07-16 | 2,522 | 252 | 51.6 / 48.3 | 48.1% | −3.4 | +0.2 | −1.1 [−3.0, +0.7] |

Word types: *repeat* = the same word (and count) was offered for the company before; *new* =
not offered before, at a company with earlier calls; *first* = the company's first call in the
data.

- **YES is overpriced.** YES settled below the ask in every 10c midpoint bucket from 10c to
  90c, by about 2 to 9 points. This isn't only the longshot effect: it's as large at 60–80c
  as at 20–30c. The settled rate also falls below the *midpoint*, by about 2 to 4 points.
- **The spread takes most of it.** NO at the bid makes +1.7c to +1.9c before fees, and +0.4c
  to +0.6c after. Both net intervals include zero.
- **It's in words seen before, not new topical words.** Repeat words and first calls favour
  NO. New topical words come out fair or slightly YES-friendly: buying NO on them lost 4.0c
  net at D-1.
- **The edge has faded (post hoc).** Through mid-2026, NO netted +2.2c to +2.9c, with
  intervals above zero. Since then it nets −1.1c to −2.0c. The market has more events and
  tighter quotes now (as with AAA gas, section 7). A rule fitted to the whole sample would be
  fitted mostly to the early period.
- **Count words** ("2+", "3+", "5+ times": 95 markets) look more overpriced still (H-1 YES −14.0
  [−25.1, −2.7]), but there are only 67 tradable quotes.

### Repeat-word test

Pairs are a word offered in a call and in the same company's previous call: 2,803 at D-1 and
3,563 at H-1 (spread ≤10c).

| Snapshot | Last quarter | n | Average mid | Settled YES | Gap vs mid [95% CI] |
|---|---|---|---|---|---|
| D-1 | hit | 1,557 | 72.8 | 69.2% | −3.6 [−5.7, −1.4] |
| D-1 | missed | 1,246 | 29.8 | 25.7% | −4.1 [−6.6, −1.7] |
| H-1 | hit | 1,974 | 72.9 | 69.9% | −3.1 [−5.0, −1.3] |
| H-1 | missed | 1,589 | 27.0 | 24.7% | −2.4 [−4.4, −0.5] |

| Walk-forward predictor | Brier minus market's (D-1) [95% CI] | (H-1) |
|---|---|---|
| Last quarter's result alone (hit rate by last result) | +0.034 [+0.028, +0.040] | +0.044 [+0.037, +0.050] |
| Price plus last quarter (logistic) | −0.001 [−0.004, +0.001] | −0.000 [−0.002, +0.001] |

Market Brier: 0.169 at D-1, 0.156 at H-1.

- **Last quarter's result does predict this quarter:** words that hit settled YES 69–70% of
  the time, misses 25–26%.
- **The price already has it.** On its own, last quarter's result is much worse than the
  price. Added to the price, it gets a full-sample coefficient of about 0 (+0.03 at D-1, −0.08
  at H-1) and no gain. Gate not passed. The same YES overpricing shows in both groups, so it
  isn't about the word's history.

### Rules: word forms and what counts (contract terms PDF and every market's rules)

- **Contract terms** (`assets.kalshi.com/contract_terms/EARNINGSMENTION.pdf`, a generic
  "NEWMENTION" template):
  - *Count:* plurals and possessives ("Immigrants", "Russia's"); open and hyphenated
    compounds ("fire station", "non-fat"); homographs whatever the meaning; the word inside
    company names; minor mispronunciations; acronyms said or spelled out; numbers said as
    words.
  - *Don't count:* other inflections ("Immigration", "running"); closed compounds
    ("wildfire"); the singular when the word is plural ("Veterans" → "Veteran" doesn't count);
    expanded acronyms ("AI" → "artificial intelligence"); homophones; text shown on slides
    but not read aloud.
  - *Dictionaries:* Merriam-Webster and the OED decide compound type.
- **What counts as said:** any company representative, *including the operator*, during the
  live call or official broadcast, *including the Q&A* (6,882 of 7,304 markets say this
  explicitly). Analysts' questions aren't mentioned, so they don't count.
- **Exceptions to watch:** 33 markets in 3 events (2 of them Micron) counted only the analyst
  call, not the prepared remarks. A word can be a list of alternatives ("VR / Virtual
  Reality", 1,068 markets) or need a count ("3+ times": 74 markets; 2+: 14; 5+: 7). Some
  strikes are "Event does not qualify", which resolves on cancellation.
- **The settlement source changed wording:** "Video ... primarily used; transcripts from news
  publications if no consensus" (to 2026-10). From 2026-09: "How this is resolved: Video ...".
  156 markets in 2026 named "internal & external (official) transcripts". Kalshi resolves on
  **video**, so a written transcript is a proxy and can miss words or render them differently.
- **The cancellation and postponement rules matter for a forward test:** a call moved within
  14 days keeps the market open.

### Gate 1: free transcript sources (terms read 2026-12-20, nothing downloaded)

| Source | What's free | Terms on automated use and storage | Verdict |
|---|---|---|---|
| **Alpha Vantage** `EARNINGS_CALL_TRANSCRIPT` | Free key; any quarter since 2010Q1; **25 requests a day** | Licence is "personal, non-commercial use". It counts as commercial only *beyond* "investment analysis, research, testing, monitoring, and any other activities that are private and individual in nature" (ToS §2(a)(i)). It's an API, so scripted calls are expected. No storage ban found | **Best free option.** Needs a free key (email sign-up). At 25 a day, 4 past quarters for ~110 January companies takes about 18 days |
| SEC EDGAR | Free, public domain ("may be copied or further distributed") | 10 requests/second, declared User-Agent | Allowed, but only where a company filed its remarks or transcript as an 8-K exhibit, which is patchy. Good for prepared remarks, rarely Q&A |
| Hugging Face sets (kurry/sp500_earnings_transcripts: 33k calls 2005–2025, MIT "for research and educational use only"; glopardo: no licence shown) | Free | Provenance not stated (Capital IQ IDs hint at a licensed vendor) | Ask the owners first; rights unclear |
| API Ninjas | Transcripts are Premium only | Storing allowed only on Business plan ($99/month) and up | Paid |
| EarningsCall.biz | Apple and Microsoft only, free | Paid plans from $60/month | Paid |
| Motley Fool, Seeking Alpha | Readable pages | Both forbid scripts and storing (Fool §7–8, SA §6) | Not usable |
| Financial Modeling Prep | — | Every page returned 403 | Not assessed |
| Company IR sites | Webcasts; some post transcripts | Terms vary by company; Meta's terms page didn't load | Case by case |

The source **is not the settlement source.** Kalshi listens to the video, so a transcript's
base rates will be slightly off, especially for alternatives, counts and compounds.

### Proposed plan (nothing locked yet)

*Superseded for Gate 2: section 17 has the locked rules.*

1. **Gate 1, for you to decide:** whether to sign up for a free Alpha Vantage key. If yes:
   first a check with no trading content. For 20 settled Kalshi calls, does the transcript's
   word count (counted under Kalshi's rules above) agree with Kalshi's result? Pass if 95% or
   more of markets agree. Only then collect the earlier quarters for companies with January
   calls, at 25 requests a day.
2. **Gate 2, January forward test (Kalshi data only, needs no transcripts).** Rule, to be
   locked by hash before 2027-01-12: at H-1, buy 1 NO at 1 − bid on every tradable quote
   (mid 10–90c, spread ≤10c), all word types. This is the simplest rule; it doesn't pick the
   repeat-word or first-call groups after seeing them. Pass: mean net P&L per contract has a
   95% call-clustered interval above zero. Scored once, on calls from 2027-01-12 to
   2027-02-28, with at least 60 calls with a trade (111 mention calls are already scheduled
   then); otherwise extend through April. Kalshi keeps the candles, so nothing has to run
   during the season. *Expectation:* the late half (−1.1c [−3.0, +0.7]) suggests it fails.
3. **Gate 2b, only if Gate 1 passes:** a base-rate model (share of a company's past
   transcripts containing the word, under Kalshi's rules). It needs a lower Brier score than
   the H-1 price on January calls before any trading rule, as in sections 5, 8 and 12.

## 16. Earnings mentions, Check A: did makers who sold YES make money? (`earnings_trades.py`)

Run 2026-12-20. Kalshi's public trade history only. Settings were fixed in the file's
docstring before any trade was downloaded.

**Setup:** every public trade in the 7,304 markets of section 15: 887,000 fills before the
call start, 599,000 of them with a YES-buying taker. A fill where the taker bought YES means a resting order sold YES at `yes_price`.
That maker earns `yes_price − settled YES` per contract. Block trades are excluded. Results are
weighted by contracts, and intervals resample whole calls.

**Maker fees:** all 232 series have `fee_type` "quadratic". In Kalshi's API schema that's the
general fee table with no maker section; `quadratic_with_maker_fees` would add maker fees at
0.25× the taker rate. No earnings series has a recorded fee change (the log starts 2025-10).
Kalshi's fee schedule PDF was behind a bot check and couldn't be read. **Primary: no maker
fee.** The table also shows a sensitivity case: 0.0175·P·(1−P) per contract.

| Fills, group | Contracts | Calls | Avg price | Maker P&L, no fee [95% CI] | With 0.0175·P(1−P) [95% CI] |
|---|---|---|---|---|---|
| All before the call | 18.45 M | 535 | 55.1c | +3.47c [+1.18, +5.87] | +3.16c [+0.87, +5.56] |
| … calls before 2026-06-25 | 10.30 M | 267 | 56.7c | +7.85c [+4.30, +11.43] | +7.53c [+3.98, +11.11] |
| … calls from 2026-06-25 | 8.15 M | 268 | 53.0c | −2.06c [−4.28, +0.15] | −2.37c [−4.59, −0.16] |
| … repeat words, early / late | 5.06 M / 4.44 M | 145 / 219 | | +8.22c / +1.87c [−1.18, +5.05] | +7.91c / +1.56c |
| … new words, early / late | 1.91 M / 2.23 M | 125 / 188 | | +10.65c / **−9.17c** [−13.40, −4.13] | +10.32c / −9.49c |
| … first call, early / late | 3.34 M / 1.48 M | 122 / 48 | | +5.68c / −3.15c [−8.20, +2.08] | +5.36c / −3.45c |
| Last 24 h only | 12.04 M | 535 | 55.3c | +4.94c [+2.31, +7.62] | +4.63c [+2.00, +7.31] |
| … late half | 4.62 M | 268 | 53.5c | +0.83c [−1.61, +3.13] | +0.53c [−1.91, +2.84] |
| … repeat words, late half | 2.47 M | 219 | 51.1c | **+4.25c [+1.35, +7.11]** | +3.95c [+1.05, +6.81] |
| … new words, late half | 1.27 M | 188 | 53.2c | −6.31c [−11.56, +0.09] | −6.62c [−11.86, −0.21] |
| Mirror: makers selling NO to NO-buyers, all | 9.29 M | 535 | 57.4c | −5.48c [−7.88, −3.24] | −5.78c |

By price (all pre-call fills, no fee): from 60c to 90c, makers made +5.8c to +7.2c, with
intervals above zero. Below 60c it was +0.9c to +3.3c, with intervals including zero.

- **Makers on the YES-selling side made money overall, all of it in the early half.** Since
  late June 2026 the same fills lose about 2c. This matches section 15: the overpricing has
  faded.
- **New topical words have flipped.** Early on, makers selling YES on them made +10.7c.
  Recently they lose 9.2c, meaning YES buyers on new words are now *right*. That's the
  opposite of a "sell YES on everything" rule.
- **Repeat words in the last 24 hours are the one cell still positive in the late half:**
  +4.25c [+1.35, +7.11] over 219 calls. It's one cell out of about 40 looked at, so it's a lead, not a
  result.
- **The mirror confirms the direction:** makers who sold NO lost 5.5c, in both halves.

**Rough depth (trades, not the book):** 18.45 million contracts were bought by YES-takers
before calls, about 2,500 per market. By YES price: 0.5 M at 0–10c, 1.5–2.4 M in each 10c
bucket from 10c to 100c (most at 50–70c). Fill sizes: median 9 contracts, 90th percentile 79,
99th 313. So a typical fill is small, but there's flow at every price.

**Caveat:** this is what existing makers earned on the orders that filled. A newcomer joins
the back of the queue and gets filled less often. Fills also come more readily when the taker
knows something (adverse selection), so a newcomer's fills would probably be worse than these
averages.

## 17. Earnings mentions, Check B: is the word in the 8-K press release? (`earnings_8k.py`)

Run 2026-12-20. SEC EDGAR (at most 5 requests a second) and Kalshi 1-minute candles. Every
setting in the file's docstring was fixed before the first SEC request. Anything added after
the main result is marked post hoc.

**Setup:** for each call, the latest 8-K with Item 2.02 that SEC accepted in the 4 days before
the call, and its EX-99.1 text. A word is "in the release" if it matches under Kalshi's
word-form rules, the required number of times. The price is the midpoint of the last 1-minute
candle at or before acceptance + 5 minutes (at most 60 minutes old, spread ≤10c).

- **Coverage:** 474 of 535 calls have a release. Skipped: 11 whose 8-K was accepted after the
  call started; 39 with no matching 8-K (mostly foreign filers); 11 whose Kalshi company label
  isn't a ticker in SEC's list (COINBASE, ADOBE, ROKU and others). JPM and GS (2 calls) are
  missing only because SEC's recent-filings list is cut short for heavy filers.
- **Scored:** 5,466 quotes in 466 calls; the word was in the release for 1,829. Another 976
  words had no tight quote, and 68 had their snapshot after the call start.
- **Timing:** the 8-K is accepted a median 55 minutes before the call (10th to 90th
  percentile 22 to 170). Acceptance times were checked against the filing pages.

### Main result

| Set | In release: mid → settled YES (gap [95% CI]) | Not in release: mid → settled YES (gap [95% CI]) | Brier, price + release minus price [95% CI] |
|---|---|---|---|
| All | 70.8 → 73.1% (+2.2 [+0.4, +4.1]) | 46.7 → 40.9% (−5.8 [−7.2, −4.4]) | **−0.0024 [−0.0043, −0.0006]** |
| Calls before 2026-07-01 | 72.3 → 74.1% (+1.8 [−0.7, +4.2]) | 49.5 → 42.2% (−7.3 [−9.4, −5.1]) | −0.0034 [−0.0066, −0.0001] |
| Calls from 2026-07-01 | 69.2 → 71.9% (+2.7 [−0.1, +5.4]) | 44.4 → 39.8% (−4.6 [−6.6, −2.7]) | +0.0002 [−0.0025, +0.0033] |

Market Brier: 0.155. Each half's walk-forward fit uses that half only, as set in advance.

- **The pre-set test passes on all calls and in the early half, not in the late half.** The
  gain is small: about 1.5% of the market's Brier score.
- **The market underreacts to the release.** Words in it settle YES slightly more often than
  priced; words missing from it settle YES clearly less often. The release's coefficient is
  about the same in both halves (+0.53 and +0.50 in log-odds).

### Post hoc: is it the release, and does it survive costs?

The blend also has an intercept, which corrects the YES overpricing of section 15 with no help
from the release. So we compared it with a price-only refit. These fits use all earlier calls.

| Brier difference [95% CI] | All | Before 2026-07-01 | From 2026-07-01 |
|---|---|---|---|
| Price-only refit minus market | −0.0012 [−0.0025, +0.0003] | −0.0023 [−0.0048, +0.0001] | −0.0002 [−0.0016, +0.0013] |
| With release minus price-only refit | −0.0013 [−0.0025, −0.0000] | −0.0011 [−0.0031, +0.0008] | −0.0014 [−0.0030, +0.0002] |

Net P&L per contract, in cents, after the taker fee, 1 contract at the quote (mid 10–90c):

| Rule at acceptance + 5 min | All | Before 2026-07-01 | From 2026-07-01 |
|---|---|---|---|
| NO, word absent | +3.6 [+1.9, +5.3] | +5.1 [+2.6, +7.6] | +2.2 [−0.1, +4.6] |
| … quote newer than the release | +3.1 [+1.1, +5.1] | +5.3 [+2.3, +8.3] | +1.4 [−1.3, +4.0] |
| … **and no count words (the Gate 2 primary)** | **+3.0 [+1.1, +4.9]** | +5.3 [+2.3, +8.3] | **+1.1 [−1.3, +3.8]** |
| NO, word absent, repeat words | +4.3 [+2.0, +6.6] | +5.6 [+1.8, +9.4] | +3.5 [+0.7, +6.4] |
| NO, word absent, new words | +0.1 [−3.4, +3.6] | +5.3 [−0.5, +10.5] | −3.5 [−8.2, +1.2] |
| NO, word absent, first call | +4.8 [+1.5, +8.2] | +4.4 [+0.2, +8.7] | +5.9 [−0.1, +11.0] (34 calls) |
| YES, word present | −0.7 [−3.2, +1.8] | −1.8 [−5.2, +1.6] | +0.5 [−3.2, +4.0] |
| NO, word present | −5.6 [−8.1, −3.1] | −4.6 [−8.0, −1.3] | −6.6 [−10.1, −3.0] |

- **About half the gain is the release and half is the general YES overpricing.** The release
  part is about the same size in both halves, but its interval only just excludes zero overall
  and includes zero in each half.
- **"NO if the word is absent" is the best lead in this market family.** It beats buying NO on
  everything (+0.4c to +0.6c, section 15), and buying NO on words that *are* in the release
  loses 5.6c. But it has faded, and its late half can't be told from zero.
- **Buying YES on words in the release doesn't pay for the spread and fee.**
- **About 20% of these quotes are older than the release.** Requiring a newer one costs the
  late half 0.8c, so part of the +2.2c may not have been available.

**Caveats:** the P&L rules were picked after seeing the results, from about 30 cells here and
about 40 in Check A. Depth is unknown (a typical fill is 9 contracts, section 16). Press
releases often reach news wires before the 8-K, so faster traders may already have acted.

### Gate 2: LOCKED 2026-12-21 (`earnings_gate2.py`)

This replaces the Gate 2 proposal in section 15. The rules are in the script's docstring. The
SHA-256 of the script and the five modules it relies on are in
`kalshi_weather/earnings_gate2_lock.json` (`earnings_gate2.py`: `8386e2dae73fdb00…`), and
scoring refuses to run if any of them changed. Everything is scored afterwards from EDGAR and
Kalshi's candles, so nothing has to run during the season.

**Primary (one rule, decides pass or fail):**

- *Trade:* buy 1 NO at 1 − bid on each word that is **not** in the 8-K's EX-99.1.
- *Release and matching:* exactly as in Check B. No release before the call means no trade.
- *Quote:* the last 1-minute candle at or before acceptance + 5 minutes. It must end after the
  acceptance time, and acceptance + 5 minutes must be before the call starts. Mid 10–90c,
  spread ≤10c.
- *Words:* all types except count words ("2+ times" and up).
- *Pass:* mean net P&L per contract, after the taker fee, has a 95% interval above zero
  (2,000 resamples of whole calls). Otherwise it fails.
- *Calls:* 2027-01-12 to 2027-05-31 (UTC start date).
- *Scored once, in June 2027.* With fewer than 200 calls that have a trade, the verdict is "not
  enough data": neither a pass nor a fail, with no extension.

**Secondary (reported, can't change the verdict):**

1. The primary rule on repeat words only (history: +4.0c [+1.4, +6.5]; late half +2.4c
   [−0.5, +5.3]).
2. The section 15 rule: buy NO on every tradable quote 1 hour before the call.
3. Brier score: price plus release minus price-only refit. Both fits are frozen in the script,
   from all 5,466 Check B quotes (calls through 2026-12-18).
4. Makers' P&L from selling YES on repeat words in the last 24 hours (Check A's lead).

**Watch only, no pass rule:** count words, and new topical words (their sign flipped in the late
half).

**February progress report:** `--progress` shows how many calls, releases and trades there are.
It shows no P&L or settlement rates, and can't pass or fail anything.

**What to expect:** if the true edge is 3c, 200 to 225 calls would pass about 6 times in 10. If it's
the late half's 1.1c, about 1 time in 7. A fail means "not shown", not "no edge".

**Gate 1 (transcripts) hasn't run:** there's no Alpha Vantage key yet. Gate 2 doesn't need it.

## 18. Did edges fade with market age or with the calendar? (`edge_age.py`)

Run 2026-12-21 on saved data only (24 weather cities, AAA gas, the scouting census sample,
earnings mentions, TSA). The settings were committed before the first result (`a0a81a6`), with
only cell counts seen. GPU markets are left out.

**Question:** did edges vanish a few months after a series or company first listed (*novelty*),
or did they vanish everywhere in 2026 (*calendar*)?

**Method:** the edge is midpoint minus settled YES on tradable quotes, in cents, before fees.
Units (companies, cities, series) are young for their first 120 days, then old. Early means before
2026-07-01. The deciding number is **D = old units early − young units late**. If the calendar did
it, old units still had the edge before July and newly listed ones never got it (D > 0). If novelty
did it, D < 0. A verdict needs D's 95% interval to exclude zero both by call or date and by week. A
cell needs at least 20 calls or dates.

### The premise holds only for earnings

Each known edge, before and from 2026-07-01 (cents, net of the taker fee unless noted):

| Edge | Before | From July | Faded? |
|---|---|---|---|
| Earnings, NO 1 hour before the call | +2.2 [+0.3, +4.0] | −0.9 [−2.7, +0.9] | Yes |
| Earnings Check A, makers selling YES (no fee) | +7.8 [+4.2, +11.2] | −2.1 [−4.2, +0.3] | Yes |
| Earnings Check B rule | +5.3 [+2.4, +8.2] | +1.1 [−1.5, +3.8] | Yes, mostly |
| Gas lead 1, daily 22:00 | +4.0 [−1.9, +8.8] | +9.2 [+4.0, +13.5] | No |
| Gas lead 2, weekly Thursday | +12.9 [−3.7, +28.5] | +13.8 [+2.2, +26.1] | No |
| Weather NYC, NO on asks under 10c | −0.1 [−1.4, +1.2] | +0.8 [−0.3, +1.7] | Never an edge after fees |
| TSA, NO on tradable quotes | −2.7 [−8.3, +3.0] | −1.3 [−10.7, +8.5] | Never an edge |
| Census, NO on tradable quotes | no data | +2.9 [−5.6, +11.4] | Can't tell |

The gas leads were picked using this whole period, so their size is flattering, but they show no
fade. Their locked test (section 9) decides whether they're real. AAA gas's early fade (section 7) was in wide spreads and
overall tight quotes, not in the leads.

### Age or calendar?

| Family | Young, early | Old, early | Young, late | Old, late | D [95% CI] | Verdict |
|---|---|---|---|---|---|---|
| **Earnings** | +4.7 (162 calls) | **+7.5** (106) | **+3.0** (83) | +1.2 (181) | **+4.5 [+0.3, +8.8]**; by week [+0.7, +8.8] | **Calendar** |
| Weather | none | +0.1 (77 dates) | −0.3 (98) | −0.3 (169) | +0.4 [−1.7, +2.6] | Can't tell (no edge to lose) |
| TSA | none | +0.8 (112) | +1.1 (63) | +3.6 (24) | −0.2 [−11.9, +10.8] | Can't tell |
| Gas | +3.5 (91) | too few (15) | +13.1 (22) | +3.0 (152) | – | Can't be tested |
| Census | none | none | +6.3 (174) | too few (9) | – | Can't be tested |
| Across weather, TSA and earnings | | | | | +1.5 [−2.5, +5.6] | **Can't tell** |

- **Within earnings, it's the calendar, not the company's age.** Companies already listed for four
  months or more had the *biggest* gap before July (+7.5c), and lost it after (+1.2c): a drop of
  6.2c [+2.6, +9.7]. At the same date, young and old companies don't differ measurably (−2.8c
  early, +1.7c late, both intervals include zero).
- **A regression with both agrees:** −1.6c [−2.4, −0.6] per 90 calendar days, and +0.2c
  [−0.6, +0.9] per 90 days of company age.
- **Check A's makers agree more strongly:** D = +15.3c [+9.3, +20.9]. Check B's rule leans the
  same way (+4.1c), but its interval includes zero [−2.0, +10.5].
- **It isn't bulletproof.** With "young" set to 90 days, D is +3.0 [−1.7, +7.3]. With the cut
  moved to August 1 it's +3.9 [−0.4, +7.9]. With 180 days or June 1 it holds.
- **Across families, our data can't tell.** Only earnings has a clear fade. Weather and TSA had
  nothing to lose on tradable quotes; gas and the census lack old markets before July.
- **There's no sign that all of Kalshi got efficient in 2026.** Under-10c YES asks were still
  1.2 to 4.5 points too high in old gas, weather and TSA markets after July, and the gas leads
  didn't fade.
- **One result points the other way:** on under-10c asks, TSA's D is −1.7 [−2.3, −1.2]
  ("novelty"). But it compares the weekly market with the new daily one, so it could just be a
  different product. The weekly gap also grew after July, so it isn't a fade.

**What "calendar" means here:** something that hit all companies' earnings markets at about the
same time. It could be the *market type* maturing (earnings mentions first listed in early 2025),
better traders arriving, or more liquidity. With one family showing the fade, we can't separate
those: a family's own age and the calendar move together.

**Limits:**

- Listing dates come from our saved data. Cities, TSA and older gas series were already listing when
  it starts, so their true ages are unknown and quotes that might be young were dropped.
- Companies listed later may differ from those listed first. Age, date and listing date are tied
  together, so no split can rule that out.
- The weather and TSA comparisons pit one old series against different new ones (NYC against four
  small cities; weekly against daily TSA).

**For Gate 2:** a new company joining the list shouldn't bring the edge back. Under Check B's rule,
old companies from July netted −0.2c [−3.3, +2.8] and young ones +4.6c [−0.2, +9.1], but that split is
one of many and doesn't change the locked rules.

## 19. Mention markets other than earnings: Gate 0 (`mention_history.py`, `mention_analysis.py`)

Run 2026-12-21. Kalshi data only, paper only, no transcripts collected. The settings are in
`mention_analysis.py`'s docstring. Its hash was stored at 16:20 UTC, before any candle was read
(`data/mentions/settings_frozen.json`), and still matched when the results were run. Checks added
later are marked post hoc (`mention_posthoc.py`).

### What exists

278 series, 258 of them with settled markets: 80,713 markets in 3,849 events. That includes 13,697
parlays, which the calibration leaves out along with count, duration and topic contracts. Spreads are
medians on two-sided quotes at the main snapshot. The full list is `data/mentions/series_census.csv`.

| Family | Series | Events | Settled markets | First listed – last settled | Volume | Spread | Now |
|---|---|---|---|---|---|---|---|
| Trump events | 21 | 421 | 11,504 | 2025-01-29 – 2026-12-18 | 377M | 2c | Active, none open today |
| Trump, "says X before a date" | 9 | 94 | 2,701 | 2025-02-21 – 2026-12-03 | 108M | 5c | Active, none open today |
| Press briefings | 2 | 67 | 1,605 | 2025-01-31 – 2026-12-16 | 27M | 2c | Active, 1 event open |
| Fed | 10 | 58 | 1,336 | 2025-01-29 – 2026-12-09 | 26M | 2c | Active, none open today |
| Business (not earnings) | 45 | 89 | 1,394 | 2025-05-14 – 2026-12-03 | 9M | 6c | Only Nvidia / Jensen Huang lately |
| Other politicians | 82 | 1,278 | 30,338 | 2024-12-19 – 2026-11-19 | 219M | 7c | Looks shelved |
| News TV | 22 | 459 | 6,441 | 2025-10-07 – 2026-11-15 | 68M | 7c | Looks shelved |
| Sports | 31 | 1,143 | 21,752 | 2025-02-08 – 2026-10-27 | 347M | 3c | Looks shelved |
| Entertainment | 36 | 240 | 3,642 | 2025-02-28 – 2026-08-08 | 68M | 4c | Looks shelved |

- "Active" means something settled in the last 30 days. "Looks shelved" means nothing did and nothing
  is open; we found no announcement. Only 8 series settled anything in those 30 days.
- Events peaked at 429 in March 2026 and fell to 73 in November.

### Is YES overpriced?

A fixed random sample of 4 words per event (6 for Trump events; all words for press briefings, Fed
and Trump "before a date"). Tradable = midpoint 10–90c, spread 10c or less, as in section 15. The
main snapshot is 1 hour before the start (24 hours after opening for "before a date"). Cents per contract.

| Family | Quotes | Events | YES gap to the ask | NO net of fees [95%] | NO net, 24 h before |
|---|---|---|---|---|---|
| All | 10,858 | 2,760 | −4.9 [−5.8, −4.0] | −0.2 [−1.1, +0.8] | +0.6 [−0.8, +1.9] |
| **Press briefings** | 726 | 31 | −13.8 [−17.7, −10.3] | **+9.1 [+5.5, +13.0]** | +7.7 [+3.7, +11.5] |
| Entertainment | 460 | 163 | −8.4 [−12.1, −4.7] | +3.2 [−0.5, +6.9] | +5.4 [+0.6, +9.9] |
| News TV | 1,051 | 373 | −8.1 [−10.9, −5.3] | +2.4 [−0.4, +5.2] | +5.9 [−1.5, +13.4] |
| Fed | 682 | 46 | −5.2 [−9.3, −1.1] | +1.1 [−3.1, +5.2] | +3.2 [−0.9, +6.9] |
| Trump events | 1,484 | 320 | −4.4 [−7.2, −1.6] | −0.4 [−3.2, +2.4] | −2.9 [−7.7, +2.4] |
| Sports | 3,022 | 1,007 | −3.1 [−4.8, −1.4] | −1.3 [−3.0, +0.3] | −3.0 [−5.0, −0.8] |
| Business | 191 | 64 | −3.8 [−10.6, +2.8] | −2.0 [−8.6, +4.7] | +2.2 [−6.3, +10.4] |
| Other politicians | 1,808 | 669 | −3.4 [−5.6, −1.1] | −2.3 [−4.6, −0.0] | +0.4 [−3.2, +4.0] |
| Trump, before a date | 1,434 | 87 | −3.1 [−5.7, −0.5] | −2.9 [−5.5, −0.1] | +0.1 [−4.7, +4.5] |

All families together, by midpoint:

| Midpoint | 10–20c | 20–30c | 30–40c | 40–50c | 50–60c | 60–70c | 70–80c | 80–90c |
|---|---|---|---|---|---|---|---|---|
| YES gap | −4.8 | −6.0 | −5.5 | −6.8 | −8.7 | −2.8 | −2.5 | −2.7 |
| NO net | +0.5 | +1.2 | +0.3 | +1.1 | +3.0 | −2.6 | −2.7 | −2.0 |

- **YES is overpriced in every price bucket, but the spread and fee take it.** Only 50–60c NO clears
  zero (+3.0 [+0.1, +5.7]), one of eight buckets and only just.
- **Press briefings are the exception**, and the only family whose 99.5% interval (for nine families)
  clears zero: [+4.0, +14.7]. NO came out ahead in all eight buckets.
- **Early vs late, NO net at the main snapshot.** All: +0.1 before July, −1.0 since. News TV:
  +6.2 [+1.9, +10.4], then +0.1. Entertainment: +4.0 [+0.2, +7.9], then −4.3 (19 events). Fed:
  +4.2, then −4.6. Press briefings: +8.5 in the first half of their events, +9.6 in the second.

**Press briefings, post hoc.** NO was ahead in 25 of 31 events. Without the best three it's
+7.2 [+4.2, +10.1]; on spreads of 3c or less, +10.1 [+6.0, +14.7]. In the best one (2026-01-20)
all 22 words settled NO, so part of the edge may be the rules (only the press secretary speaking officially
counts), not word frequency. The weak points:

- 27 of the 31 events are from before July. The four since netted −0.9, +13.1, −31.5 (2 words)
  and +3.4.
- Volume fell from 1–2M contracts per briefing in spring to 13,000–300,000 since July.
- Depth is unknown. The start time is Kalshi's milestone, which could have been revised after the
  event; the 24-hour snapshot is less exposed to that and also shows the edge.

### Did each family fade, and when?

Midpoint minus settled YES (section 18's measure, before fees), before and from 2026-07-01:

| Family | Launch | Before | From July | Change [95%] | Verdict |
|---|---|---|---|---|---|
| Earnings (reference) | 2025-03-12 | +5.9 | +1.7 | +4.2 [+1.7, +6.7] | Faded |
| News TV | 2025-10-07 | +10.6 | +3.7 | +6.9 [+0.9, +12.5] | Faded |
| Business | 2025-06-09 | +11.7 | −6.8 | +18.5 [+4.7, +32.0] | Faded (38 and 29 events) |
| Sports | 2025-09-26 | +1.2 | +0.7 | +0.5 [−4.5, +5.6] | Nothing to fade by July |
| Other politicians | 2025-03-16 | +2.0 | +2.1 | −0.1 [−5.3, +5.2] | Nothing to fade |
| Trump events | 2025-02-19 | +0.2 | +5.4 | −5.2 [−10.7, +0.3] | Nothing to fade |
| Trump, before a date | 2025-05-31 | +0.1 | +3.2 | −3.2 [−8.5, +2.2] | Nothing to fade |
| Press briefings, Fed, entertainment | | | | | Can't be tested (5, 18 and 19 events since July) |

By quarter (events in brackets):

| Family | 2025 Q4 | 2026 Q1 | 2026 Q2 | 2026 Q3 | 2026 Q4 |
|---|---|---|---|---|---|
| Earnings | +9.8 (56) | +4.6 (96) | +4.7 (90) | +2.8 (117) | +0.7 (147) |
| News TV | +32.8 (10) | +9.6 (62) | +7.5 (84) | +5.4 (144) | +0.0 (74) |
| Entertainment | +12.7 (59) | +5.8 (37) | +4.3 (62) | +0.9 (19) | – |
| Sports | +8.3 (130) | +0.9 (378) | −0.6 (395) | +0.7 (115) | – |
| Fed | +8.9 (12) | +7.5 (6) | +8.2 (9) | −0.9 (9) | −1.6 (9) |

**Age or calendar? The preset rule says "calendar", but don't lean on it.**

- The rule pooled the families launched 90+ days after earnings, at ages when earnings hadn't faded
  yet. Sports and news TV qualified: +3.7 [+0.0, +7.4], by week [+0.3, +8.0]. That barely clears
  zero, and it's nearly all news TV.
- **July isn't special (post hoc).** Those families shrink at every cut from January to July, and
  were already fading before July: +5.4 [+1.2, +9.3] at an April cut using pre-July data only.
- What the data does show: **they didn't fade on earnings' timetable.** At 240–360 days old,
  earnings still had +6.7, against +4.8 for news TV, +3.9 for entertainment and −3.1 for sports.
- That fits the calendar, and it also fits newer families fading faster at their own pace. The three
  late families launched within three months of each other, so their age and the date move together.
- Section 18's test inside each family (young vs old series) can't tell either: D = +1.8 [−2.9, +6.7].
- It wasn't everything at once: Trump and other politicians had no clear gap before July to lose.

### Transcript archives: terms only

Terms read 2026-12-21; nothing was collected. Kalshi settles on video first, so any transcript is a proxy.

| Source | Covers | Terms | Use? |
|---|---|---|---|
| Federal Reserve | Press conferences, speeches | Public domain, may be copied and distributed; cite the Board | **Yes** |
| govinfo (API, free key) | Presidential documents, hearings | Government documents generally free to reprint; third-party material excepted | **Yes**, but coverage of unscripted remarks not checked |
| Supreme Court | Oral arguments | Posted the same day; no reuse restriction found | Probably |
| ECB | Press conferences | Free with citation | Probably |
| whitehouse.gov | Briefings, Trump remarks | Government material isn't copyrighted, but news reports say most transcripts were removed in May 2025 | Legal, but mostly missing |
| American Presidency Project | Presidents, some briefings | One copy for personal home use | No bulk use without permission |
| GDELT | TV news | Datasets free with citation; TV terms not described there | Check further |
| C-SPAN | Political events | Search result only: non-commercial video use; transcripts not addressed | Unclear |
| YouTube, Fox News | Most speakers | Automated access barred | No |
| Internet Archive TV, Rev, Roll Call/Factba.se, CNN, State Department | Various | Terms pages wouldn't load | Unknown |

So the Fed is the one family with a clean, free archive. Press briefings, the family with the edge, have
no confirmed one. We found no clean source for sports, entertainment or most politicians.

### Gate 3: LOCKED 2026-12-21 (`briefing_gate.py`)

The frozen Gate 0 rule, run forward: buy 1 NO at the bid 1 hour before each press briefing, on every
tradable quote, net of fees. The lock (`briefing_gate_lock.json`, 22:02 UTC) holds the SHA-256 of
`briefing_gate.py` and the four files that define the rule (`mention_analysis.py`, `mention_history.py`,
`earnings_analysis.py`, `scout_calibration.py`). `--progress` and `--score` refuse to run if any of them
changed. Gate 2's files were not edited.

- **Counts:** briefings whose milestone start and settlement both fall from 2026-12-22 to 2027-12-31, with at
  least one tradable quote. Only markets whose rules name a press-secretary briefing count, so a series
  renamed later still counts and Leavitt's other speeches don't. (Gate 0 counted one of those by mistake:
  her RNC speech on 2026-09-11, 2 words, −31.5c. Leaving it out only helps Gate 0's result.)
- **Size: the first 25 such briefings.** Resampling the 31 Gate 0 briefings, with every word shifted so the
  true edge is 5c, 25 briefings pass about 71% of the time (24: 70.5%, 23: 67%, 26: 74%). With a true edge of
  zero, about 3% pass.
- **Verdict:** PASS if the 95% interval (2,000 resamples of whole briefings) is above zero, else FAIL.
  `--score` refuses until 25 have settled or it's 2027-12-31. Fewer than 25 by then: NOT ENOUGH DATA, no
  extension. Scored once. Secondary, reported only: the same briefings 24 hours before, and the 99.5%
  interval.
- **Likely timing: past the deadline.** Since July only 3 briefings would have qualified (July 16 and 23,
  October 13), about one every two months. None has happened since October 13, and the open event has no
  scheduled start yet. At that pace 25 takes about four years, and 2027 would yield about 6. From
  January to April 2026 Kalshi listed about 3 a month; at that pace it would take about 8 months.
  NOT ENOUGH DATA is the most likely outcome unless listings pick up.
- The download path was checked before the lock, read-only, on July–December briefings: it reproduced
  Gate 0's per-briefing results exactly (−0.9, +13.1, +3.4c).

### Proposed, not installed or locked: do new series start out mispriced? (`young_series.py`)

**Existing data (exploratory, saved data only).** The first 90 days of each series across 10 families
with 5 or more such series (459 series: census, earnings companies, and the mention families). Cents per
contract on tradable quotes:

| Rule | Across families, equal weight [95%, resampling families] | Families above zero |
|---|---|---|
| Midpoint − settled YES (no costs) | **+4.0 [+1.4, +6.5]** | **8 of 10** |
| R1: NO at the bid, net of fees | +0.3 [−2.6, +2.8] | 5 of 10 |
| R2: NO when the YES ask is under 10c | −1.7 [−4.9, +1.1] | 3 of 8 |
| R3: YES at the ask, net of fees | −7.8 [−10.2, −5.3] | 0 of 10 |

- **The general finding is that young series price YES too high at the midpoint, not that any
  trade pays.** That holds in 8 of 10 families, with news TV, entertainment and earnings strongest.
  Other politicians and Trump "before a date" go the other way. Once the spread and fee are paid, NO
  breaks even on average. The longshot rule doesn't carry over from weather and gas.
- So the rule to lock is the **midpoint gap**, which answers the question asked (are new types
  mispriced?). NO's net P&L would be reported alongside as the trading check. A test of NO's P&L alone
  would need about 1,400 new series to detect 1c.
- **Caveat:** 7 of the 10 families are mention markets. The census is the only broad sample (102 series:
  +6.6, interval [−4.9, +17.7]).

**Corrected measure, 2026-12-21: not installed** (`novelty_size.py`, saved data only). A positive gap in
new series proves nothing on its own, because established series have one too. So the measure became
each new series' first-90-day gap minus the gap in established series (listed 120+ days, as in section
18) of the same family over the same 90 days. If the family has fewer than 20 such quotes, all families
are used instead (88 of 406 series). Equal weight per new series, fixed before the numbers were seen.
The interval resamples groups of series launched in the same family and month, because those share a
comparison.

| Family | New series | New gap | Established gap | Difference |
|---|---|---|---|---|
| Earnings (companies) | 152 | +6.1 | +6.0 | +0.2 |
| Census | 66 | +11.6 | +16.0 | −4.4 |
| Other politicians | 49 | +2.5 | +4.4 | −1.9 |
| Business | 36 | +1.0 | +3.6 | −2.6 |
| Entertainment | 25 | +11.2 | +6.1 | +5.1 |
| Sports | 23 | +7.7 | +4.4 | +3.4 |
| News TV | 22 | +13.5 | +5.3 | +8.2 |
| **All, equal weight** | **406** | | | **−0.5 [−3.4, +2.1]** |

- **No novelty premium.** New series are no more mispriced than established series at the same dates.
  This matches section 18's "calendar, not age".
- **Too many series needed:** 713 new series for 80% power at a true 3c difference (560 for 70%), and about
  400 only at 4c. That's over the ~400 limit, so the watcher wasn't installed and nothing was locked.
- A quote-weighted version would need fewer (321 at 3c), but it wasn't the measure fixed in advance, and
  its estimate is −1.8c [−3.8, −0.1], which points away from novelty.

### What this means

- Nothing here is ready to trade. Press briefings are the one lead: a big gap on few events, thin
  lately. It's now in a locked forward test (Gate 3, below), which will probably take longer than its
  deadline allows.
- **Limits:** hourly best quotes only, no depth. Words in one event move together, so events are the
  real sample size. Before about September 2025 most events have no scheduled start; those use the busiest hour
  as an estimate, for the 24-hour snapshot only (within 3 hours of the true start 94% of the time where
  we could check).

## 20. Check A across families: do makers selling YES, or selling longshots, still make money? (`maker_check.py`)

Run 2026-12-21. Kalshi's public trade history only, for markets with event dates from 2026-07-01 to
2026-12-20. Settings were frozen in `data/maker_check/settings_frozen.json` (2026-12-21T23:12:57Z,
file hash) before any trade was downloaded; the report confirms the file still matches.

**Setup:** a seeded sample of whole events, up to 1,500 markets per family: weather (24 high-temperature
series), AAA gas (3), TSA (2), the scouting census minus TSA (83 series), and the mention markets of
section 19 (71). Fills are public non-block trades from listing until close (mentions: until the scheduled
start). A YES-buying taker means a resting order sold YES; that maker earns `yes_price − settled YES`.
"Longshot-sellers" are makers who sold whichever side was priced under 10c. Each series' fee type and
recorded fee changes were applied by date, rounded up to $0.0001 per fill. Results are weighted by
contracts. Intervals resample days (weather, gas, TSA), candidate days (census) or events (mentions).

**Fees:** 182 of the 183 series are `quadratic` (no maker fee). The one exception is monthly gas
(`KXAAAGASM`, `quadratic_with_maker_fees` ×1). Fees cost makers 0.02c per contract on gas YES-sales and
nothing elsewhere, so fee type doesn't change any conclusion below.

| Family | Fills | YES-sellers [95% CI] | Longshot-sellers [95% CI] | Mirror: NO-sellers |
|---|---|---|---|---|
| Weather | 0.95 M | +0.40c [−0.72, +1.32] | +0.67c [−0.29, +1.38] | +0.61c [−0.60, +2.02] |
| Gas | 0.44 M | −0.20c [−3.36, +3.23] | −0.14c [−1.83, +1.50] | −1.76c [−4.69, +1.40] |
| TSA | 0.02 M | +0.72c [−5.89, +7.10] | +0.20c [−3.66, +2.73] | −3.16c [−11.18, +4.68] |
| Census | 0.06 M | +2.42c [−1.24, +5.73] | +1.24c [−0.37, +2.23] | **−5.01c [−9.31, −0.86]** |
| Mentions | 0.33 M | −2.41c [−7.58, +3.17] | −0.49c [−3.88, +2.38] | +1.12c [−4.20, +4.53] |

- **No family's headline rule makes money with an interval above zero.** Selling YES across the board
  is roughly break-even everywhere since July; in mention markets it now loses about 2c, in line with
  section 16's late-half earnings result (−2.1c).
- **Selling longshots is about break-even too.** Weather comes closest (+0.67c), and splits into the two
  sides below.
- **Census YES is still overpriced, from the other side:** makers who sold NO (bought YES) lost 5.0c.
  Selling YES there earned +2.4c, interval including zero.

**Cells with intervals above zero, checked afterwards for concentration** (about 115 cells were
computed, so about 6 would clear zero by chance):

| Cell | Estimate [95% CI] | Without the 3 biggest days or events | Equal weight per cluster | Clusters positive |
|---|---|---|---|---|
| Weather, longshot NO sold (maker buys YES above 90c) | +1.34c [+0.49, +1.91] | +1.70c | +1.51c | 120 / 129 |
| Weather, YES-sellers, Oct–Dec | +0.81c [+0.35, +1.14] | | | |
| Weather, YES-sellers, >24 h before the end | +1.68c [+0.50, +2.76] | | | |
| Mentions, longshot NO sold | +1.57c [+1.11, +2.21] | +2.00c | −0.99c | 69 / 74 |
| Census, longshot-sellers, Jul–Sep | +1.80c [+0.49, +2.75] | | | |

- **Weather near-certain brackets are the only broad one.** Makers who bought YES above 90c (selling the
  sub-10c NO) made about 1.3–1.7c a contract, positive on 120 of 129 days, spread over LA, New York and
  others (Miami negative). This is the same longshot bias as section 1, seen from the favourite's side.
  Overall weather YES-sellers, equal-weighted by day, are −0.25c, so the YES-selling cells above lean on
  big days.
- **The mentions longshot cell is one series:** 83% of its contracts are `KXTRUMPSAY`, 79% fall on 3
  events, and equal-weighted by event it's −1.0c.
- Weather makers selling YES at 70–80c lost 10.3c [−15.4, −4.8]: favourites are underpriced there too.

**Depth (trades, not the book):**

| Family | Markets with fills | Contracts | Per market | Fill size median / p90 / p99 | Longshot contracts (fill median) |
|---|---|---|---|---|---|
| Weather | 1,494 | 21.8 M | 14,600 | 5 / 34 / 281 | 10.7 M (8) |
| Gas | 1,466 | 40.6 M | 27,700 | 10 / 163 / 1,065 | 15.8 M (31) |
| TSA | 772 | 0.60 M | 780 | 6 / 96 / 337 | 0.15 M (10) |
| Census | 1,227 | 3.6 M | 2,900 | 9 / 109 / 1,000 | 0.85 M (19) |
| Mentions | 1,480 | 13.7 M | 9,200 | 8 / 79 / 500 | 6.9 M (24) |

About half of all contracts trade at a sold price under 10c or over 90c. In the weather near-certain cell,
1.2 M contracts earned about $16,000 across the sample's 129 days: roughly $125 a day, shared by every
maker in 1,450 markets.

**Caveat:** as in section 16, this is what existing makers earned on orders that filled. A newcomer
joins the back of the queue and is filled less often, and more often when the taker knows something.

**What this means:** no maker rule clears zero across a family since July. The weather favourite side
(buy YES above 90c as a maker) is the one consistent cell, about 1.5c on small fills; it's a lead for the
live order-book logger to size, not a strategy.

One detail of the cell, kept as is: "NO under 10c" is computed as `1 - yes_price < 0.10` in floating point,
which also lets in NO bought at exactly 10c (YES at 90c).

### Gate 4: LOCKED 2026-12-22 (`favourite_gate.py`)

The weather favourite cell, tested forward on public trades exactly as in Check A. Hashes of
`favourite_gate.py` and `maker_check.py` are in `favourite_gate_lock.json`; `--progress` and `--score`
refuse to run if either changes, and `--score` runs once.

- **Markets:** every settled market of the 24 city series, market dates from 2027-01-01, no sampling.
- **Rule:** fills where the taker bought NO under 10c, before close, not block trades. The maker's P&L is
  settled YES − yes_price − maker fee (by each series' fee type at the time). Contract-weighted, intervals
  resample whole days.
- **Sample:** the first 30 market dates with such a fill, once all their markets have settled.
- **Verdict:** PASS if the **99%** interval's lower end is above zero. Fewer than 30 days by 2027-12-31:
  NOT ENOUGH DATA.
- **Why 30 days and 99%:** each day is many small wins and the occasional large loss, so a 95% bootstrap
  interval over a short run often misses the losses and passes a zero edge. Simulated days of 24 cities,
  each drawn from the Check A sample (city results on the same day are uncorrelated, 0.006 over 74 days):

  | Days | Rule | True +1.34c passes | True +0.67c | True 0c (false pass) |
  |---|---|---|---|---|
  | 8 | 95% | 70% | 44% | 32% |
  | 15 | 99% | 71% | 34% | 17% |
  | **30** | **99%** | **96%** | **52%** | **3.8%** |
  | 50 | 99% | 100% | 71% | 3.0% |

  70% power alone would take 8 days, but then a zero edge passes a third of the time. 30 days is the fewest
  with 70%+ power and under 5% false passes. If the true edge is half the Check A estimate (likely, since
  it was picked from about 115 cells), the test passes only about half the time.
- **When:** every city trades daily, so the 30th day should be 2027-01-30 and the test can be scored from
  about **2027-02-01** (the markets settle the morning after; a scoring run pulls about 4,300 markets' trades
  and takes about an hour).

## Open questions

1. **Depth:** how many contracts actually rest at the best NO price on
   under-10c brackets? This decides whether the 10-to-25-contract fee
   saving is real. The live order-book logger will answer it.
   **Gap: no weather snapshots from 2026-12-21 16:30Z to 23:45Z** (28 runs). IEM's server timed out,
   the forecast fetch ran past the task's 10-minute limit, and each run was stopped before it saved
   anything. Since 2026-12-22 the order books are saved before IEM is asked, with short timeouts and a
   4-minute IEM budget. The Zillow recorder also missed 6 runs (16:25Z to 17:25Z) while a bulk candle
   download of ours held Kalshi's rate limit.
2. **Forecasts:** NBM/GFS MOS text forecasts lose to the market (section
   5), and add nothing on top of it (section 6). Any forecast edge would
   need inputs the market might be slow to use: hourly NBM, HRRR, or live
   observations on the day, especially for highs set near midnight.
   Untested.
3. **Fee status:** which fee rounding applies to this account?
4. **Gas leads:** do they survive the locked forward test (section 9)?
5. **Gas information:** what tells the daily market AAA's next value during
   the day before? A model would need that, or something equally fresh, to
   compete.
6. **Scouting picks (section 10):** does public data beat the price for
   OpenRouter or ERCOT, at a time when the market can still be traded? (TSA: no,
   section 12. OpenRouter and ERCOT are parked, section 14.)
7. **Zillow (section 11):** how far does the January 6 press release pin down the
   city values, and what comes out between then and January 16?
8. **OpenRouter (section 14), parked:** do the API totals reproduce Kalshi's settled
   values? This needs a key. (ERCOT is parked too.)
9. **GPU compute (section 13):** when do the markets return, and in what form? Does the
   early-snapshot momentum lead survive outside the 2026 rally?
10. **Earnings mentions (sections 15 to 17):** does buying NO on words absent from the press
    release hold up in the locked forward test (Gate 2, scored in June 2027)? Do past
    transcripts give base rates the price lacks (Gate 1, waiting for an Alpha Vantage key)?
11. **Press-briefing mentions (section 19):** does the NO edge hold in Gate 3 (25 briefings, by
    2027-12-31), how many contracts can be filled, and is there a usable transcript source?
12. **New series (section 19):** shelved. Measured against established series over the same dates, new series
    show no extra mispricing in saved data, and a forward test would need about 700 of them.
13. **Weather favourites (section 20):** does the cell hold in Gate 4 (30 days from 2027-01-01, score from
    about 2027-02-01)? Can a maker resting YES bids above 90c get filled often enough, and at what queue
    position? The live order-book logger can size this.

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

# AAA gas (the download takes about 30 minutes; finished series are skipped)
python -m kalshi_weather.gas_history --days 365
python -m kalshi_weather.eia --start 2025-11-01
python -m kalshi_weather.gas_calibration
python -m kalshi_weather.gas_wholesale
python -m kalshi_weather.gas_model

# Locked forward test: downloads newly settled markets, then reports
python -m kalshi_weather.gas_leads --download

# Zillow market recorder (one snapshot; scripts/install_zillow_logger_task.ps1 schedules it)
python -m kalshi_weather.zillow_logger

# One-minute Zillow recording and press-release watch (times are ET)
python -m kalshi_weather.zillow_burst --from 2027-01-05T18:00 --until 2027-01-06T12:00
python -m kalshi_weather.zillow_sources --from 2027-01-05T18:00 --until 2027-01-18T12:00

# TSA model (the locked file must not change; see data/tsa/lock.json)
python -m kalshi_weather.tsa_model --download
python -m kalshi_weather.tsa_model

# GPU compute markets (download about 15 minutes; finished series are skipped)
python -m kalshi_weather.gpu_history --since 2026-03-01
python -m kalshi_weather.gpu_analysis
python -m kalshi_weather.gpu_watch   # daily relaunch check (scripts/install_gpu_watch_task.ps1)

# Earnings-call mention markets (download about 35 minutes; finished series are skipped)
python -m kalshi_weather.earnings_history
python -m kalshi_weather.earnings_analysis
python -m kalshi_weather.earnings_trades --download   # Check A (about 75 minutes)
python -m kalshi_weather.earnings_8k --download       # Check B (needs SEC_USER_AGENT in .env)
python -m kalshi_weather.earnings_8k --posthoc        # Check B breakdown
python -m kalshi_weather.earnings_gate2 --verify      # Gate 2, locked: --progress in February, --score once in June 2027
python -m kalshi_weather.earnings_av                  # Gate 1 (needs ALPHAVANTAGE_API_KEY in .env)

# Market age vs calendar (saved data only, about 30 seconds)
python -m kalshi_weather.edge_age

# Other mention markets (metadata about 8 minutes, candles about 80; finished series are skipped)
python -m kalshi_weather.mention_history --meta
python -m kalshi_weather.mention_history --candles
python -m kalshi_weather.mention_analysis             # frozen settings, about 4 minutes
python -m kalshi_weather.mention_posthoc              # checks added after the results
python -m kalshi_weather.briefing_gate --verify       # Gate 3, locked: --progress any time, --score at 25 briefings or 2027-12-31
python -m kalshi_weather.young_series                 # first 90 days of each series, exploratory (about 30 seconds)
python -m kalshi_weather.novelty_size                 # new minus established series, sizing (about 30 seconds)
python -m kalshi_weather.maker_check --download       # Check A across families: trades (about 75 minutes, polite)
python -m kalshi_weather.maker_check                  # report (frozen settings, about 30 seconds)
python -m kalshi_weather.favourite_gate --verify      # Gate 4, locked: --progress any time, --score from about 2027-02-01

# Scouting (the scan takes about 1.5 hours and resumes if stopped; delete
# data/series_scan and data/scout to start a new window)
python -m kalshi_weather.series_scan --days 183
python -m kalshi_weather.series_report
python -m kalshi_weather.scout_calibration --download
python -m kalshi_weather.scout_rank
```

The input CSVs come from `history.py`, `forecasts.py` and
`download_cities.py`. They're in `data/`, which is gitignored, so a fresh
clone has to download them again.
