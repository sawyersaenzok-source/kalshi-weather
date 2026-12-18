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

## Open questions

1. **Depth:** how many contracts actually rest at the best NO price on
   under-10c brackets? This decides whether the 10-to-25-contract fee
   saving is real. The live order-book logger will answer it.
2. **Forecasts:** can a forecast-based probability (NBM/MOS against the
   rules' station) beat price calibration, especially on edge-of-day highs?
   We have the NYC forecast archive (`forecasts.py`) but haven't scored a
   forecast model yet.
3. **Fee status:** which fee rounding applies to this account?

## Reproducing

```powershell
$M = "data/kxhighny_20251218_20261218_markets.csv"
$C = "data/kxhighny_20251218_20261218_candles_1h.csv"
python -m kalshi_weather.calibration --markets $M --candles $C
python -m kalshi_weather.backtest_no --markets $M --candles $C --cli data/knyc_cli_2025_2026.json
python -m kalshi_weather.no_robustness --markets $M
python -m kalshi_weather.city_compare
```

The input CSVs come from `history.py`, `forecasts.py` and
`download_cities.py`. They're in `data/`, which is gitignored, so a fresh
clone has to download them again.
