# Kalshi market research

**Can public data and simple rules beat prediction-market prices after fees? In most of these tests, no.**

Paper research only. No orders were ever placed, and nothing in this repo can place one.

## Question

Kalshi lists contracts that pay $1 if an event happens, so a price is a probability. I asked two things:
are those prices biased, and does any bias survive the spread and the fee?

## Why it matters for investing

A bias in a price is not a profit. This project measures the gap between the two: trading costs, results that
don't repeat in later data, and rules that only look good because many were tried.

## Data

| Source | Used for |
|---|---|
| Kalshi public market data | Prices, trades and settlements |
| National Weather Service forecasts (via Iowa State's IEM archive) | Temperature model |
| EIA wholesale fuel prices | Gas price model |
| TSA daily passenger counts | Passenger model |
| SEC EDGAR 8-K press releases | Earnings-call word markets |

**No Kalshi data files are included.** Kalshi test files use invented numbers in the API's format. To rerun the analysis, download
the data yourself under Kalshi's terms.

## Method

- **The market price is the benchmark.** A model must predict better than the price before any trading test is run.
- **Walk-forward:** each forecast uses only what was public at that moment.
- **Held-back data:** the city ranking was checked on two months not used to build it.
- **Locked forward tests:** the best leads are frozen, with file hashes and a pass mark set before the data exists.
  Each is scored once.
- Confidence intervals resample whole days or events, because contracts on the same event move together.

## Results

Brackets are 95% intervals. For Brier scores, lower is better.

**Models against the market price**

| Test | Model | Market | Verdict |
|---|---|---|---|
| NYC daily high temperature (Brier, 1,028 day-snapshots) | 0.703 | 0.594 | Market wins |
| Daily US gas price (Brier, 215 dates) | 0.076 | 0.028 | Market wins |
| TSA passenger counts (18 snapshots) | better at 0 | better at 18 | Market wins |

**Trading rules after fees**

| Rule | Result | Verdict |
|---|---|---|
| Bet against NYC temperature longshots (2,151 paper trades) | Won 97.5% of the time, yet **−$10.45** with fees rounded to the cent, +$6.63 with the finest rounding | Both intervals include zero |
| Best 2 of 24 cities, on held-back months | −$0.50 and −$0.13 | Didn't repeat |
| Bet against words in earnings calls (535 calls, 1 hour before) | +0.6¢ per contract [−0.7, +1.8] | Not shown; negative since July 2026 |
| Same, only words missing from the press release | +3.0¢ [+1.1, +4.9]; since July +1.1¢ [−1.3, +3.8] | Lead, fading |
| Bet against words in White House briefings (31 events) | +9.1¢ [+5.5, +13.0] | Lead, but only 4 events since July |
| Resting orders buying temperature favorites above 90¢ | +1.3¢ [+0.5, +1.9] | Lead, picked from about 115 cells |

I also scanned all 18,226 Kalshi series. None of the 20 best candidates showed an established edge.

## What failed, and why

- **The longshot bias is real but about the size of the fee.** It shows up in all 24 cities, and costs absorb it.
- **Public forecasts were already in the price.** Blending my weather model with the market put 93% to 100% of the
  weight on the market.
- **Edges faded.** The earnings-call edge was +2.2¢ to +2.9¢ in the first half of the data and −1.1¢ to −2.0¢ in the second.
- **The remaining leads were found by looking at many results.** Some would look good by luck, which is why they
  now face locked tests. I expect some or all to fail.
- **Fills are optimistic.** Most tests assume one contract at the best quote. Order-book depth is mostly unknown.

## Next steps

No forward test has been scored yet:

| Locked test | Scored |
|---|---|
| Temperature favorites | From about February 2027 |
| Two gas-price leads | From about March and June 2027 |
| Earnings press releases | June 2027 |
| White House briefings | After 25 new briefings, or at the end of 2027 (probably too few) |

## Run it

Windows, Python 3.14:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest                                          # offline, no keys needed
python -m kalshi_weather.history --days 365     # download NYC markets and prices
```

Some analyses need free keys; see `.env.example`. Every command is listed at the end of [FINDINGS.md](FINDINGS.md), which
also has the full results.

## License

MIT for the code. Third-party data keeps its own terms. Not affiliated with Kalshi.
