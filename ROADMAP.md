# finstock roadmap: the analysis step

From extracted data to a buy/sell signal that is backtested on point-in-time data, then integrated into emfin.
Status as of 2026-12-13.

| Phase | What | Status |
|---|---|---|
| Data validity | Every filed version kept, `as_of` views, amendments, IR recheck | done (7c43939) |
| 0 | Fix the inputs | done (bb0b8d2) |
| 1 | Business quality | done (7f9fab7) |
| 1b | Market behaviour | done |
| 2 | What the price implies (reverse DCF, the first model plugin) | done |
| 3 | Scenarios (scenario DCF, the second model plugin) | next |
| 4 | Peers | open |
| 5 | API for the emfin dashboard | open |
| 6 | Buy/sell signal and point-in-time backtest | open |
| 7 | emfin integration | open |

## Decisions that apply to every phase

- **Both lease views, side by side, each internally consistent.**
  - Rent in cash flow: rent is an operating cost; EV = market cap + financial net debt (cash and investments
    subtracted).
  - Lease-adjusted: lease liabilities count as debt and cash flow is before lease payments (EBITDAR). Before ASC 842
    (2019) the lease debt is estimated from the 10-K lease payment schedule.

  Chipotle has no borrowings but about $5.1B of lease liabilities, so one view alone misleads the peer comparison.
- **No report inside finstock.** The report is a dashboard in emfin. finstock exposes chart-ready `api.get_*`
  outputs with stable shapes.
- **Signal before the emfin integration**, because an honest backtest shapes how the data is stored.
- **Valuation models are plugins**, registered like company plugins. Every model gets the same point-in-time input
  bundle per company and date, and returns a value per share or an implied figure, its assumptions, the lease view
  and its name.
- **No personalised advice:** the signal is model output for your own research.

## Data validity (done)

- `extract` keeps every value each document gave, with its filing date (`*_versions.csv`). The usual tables are the
  latest view of them.
- Every `api.get_*` takes `as_of`: only what was filed by that day, as first reported.
- `finstock restatements` lists values that later filings changed.
- 10-K/A and 10-Q/A are crawled.
- `crawl --source ir --recheck` keeps a new version of a website document that changed at the same address.
- Investor-site documents come from the Wayback Machine where the site itself can't be crawled (Chipotle).

## Phase 0: fix the inputs (done)

- Net debt subtracts cash and short- and long-term investments. A company that tags no debt has none, so
  Chipotle's net debt is its net cash.
- Chipotle's rent (`rent_expense`, `lease_cost_total`) and its prices.
- SPY as the market benchmark (`api.get_benchmark`).

## Phase 1: business quality (done)

Reported figures only, no market data, no assumptions. `show --quality`, `api.get_quality`,
`api.get_guidance_record`.

- **Returns:** NOPAT, invested capital, ROIC, return on new capital and reinvestment rate, in both lease views.
- **Growth split:** sales growth = comparable sales x unit growth x a remainder (currency, refranchising, new units).
  A large remainder also points at a reading error. McDonald's uses system sales through a plugin hook, because its
  revenue is mostly rent and royalties.
- **Unit economics:** sales and operating income per unit against the company's own average, capex per opening.
- **Guidance track record:** hit rate per item, median miss against the midpoint, how often guidance was raised or
  cut.

## Phase 1b: market behaviour (done)

Descriptive only: no trading signals, no chart patterns, no RSI or MACD. Daily open, high and low prices are
stored (from 2000; MCD's Stooq prices before 2000 are closes only), so the dashboard can draw candlesticks.

- Momentum and trend.
- Relative strength against SPY and the peers.
- Volatility, beta and drawdowns.
- Valuation bands against each stock's own history.
- The price reaction around every results release, guidance change and long-term target date.

Built as `show --market` and `api.get_price_history`, `get_market_summary`, `get_valuation_bands`, `get_events`,
`get_event_reactions`. Website documents without a listed date are dated from their own header, which dates
Starbucks' 2022 Investor Day (13 Sep) and 2023 Reinvention Update (2 Nov).

Gaps closed after the first build: Starbucks guidance given only on the calls (fiscal 2022, the 2024 cuts) is read
from the transcripts; the 2026 Investor Day is dated and its FY2028 targets read; Chipotle's two 2016 results
releases that were mis-tagged at the SEC are in; a new year's first outlook is its own event type.

Left for later phases: the valuation bands pair a quarter-end price with earnings published weeks later (phase 2
builds the point-in-time inputs); results events start in October 2004 (8-K item 2.02); McDonald's monthly sales
releases (to about 2012) could become their own event type; returns are in dollars only.

## Phase 2: what the price implies (done)

`finstock/valuation/` holds the discounting, the terminal value and a solver (bisection, no SciPy). It starts with
the model-plugin interface; the reverse DCF is the first plugin.

- **Cash flow:** free cash flow after share-based pay, in both lease views.
- **Discount rate:** the 10-year Treasury yield plus beta x an equity risk premium. Beta comes from five years of
  monthly returns against SPY; the premium can be set (default 5%). A sensitivity grid shows how much the choice
  matters.
- **Reverse DCF:** solve for the 10-year cash-flow growth, fading to a terminal rate, that reproduces today's
  enterprise value. Also shown as implied revenue growth and implied unit counts.
- **History:** the same solve at every fiscal year end since FY2010, to see how expectations moved (Chipotle in
  2016, Starbucks in 2024).
- **Checks:** the model reproduces the market value, the solution is unique, the discount rate exceeds terminal
  growth, and years with negative cash flow are flagged.
- **Output:** `show --implied`, `api.get_implied`.

Built as above, with these choices: the discount rate is the WACC (cost of equity as planned, debt at its reported
interest, leases at their discount rate), because the cash flow is before financing; beta is adjusted towards 1;
terminal growth is at most the 10-year yield; the base cash flow is the latest revenue at the 3-year average FCF
margin; the history runs on each 10-K filing day, not the fiscal year end, so it uses only what was known.
Before ASC 842 no lease rate was known yet, so the lease schedule is discounted at the cost of debt. Between 10-Ks
the base is the four quarters up to the latest balance sheet and the forecast starts there. The history also shows
the growth that followed (`realized_growth_5y`), the first look at how good the market's expectations were;
phase 6 builds on it.

## Phase 3: scenarios from the company's own numbers

The scenario DCF is the second model plugin.

- **Driver model:** units x revenue per unit gives revenue; then a margin path, reinvestment from capex per opening,
  and tax lead to cash flow and a value per share.
- **Scenarios, built automatically:**
  - history: five-year averages;
  - guidance: the current outlook;
  - long-term targets: McDonald's 50,000 restaurants (now for 2028), Starbucks about 55,000 stores by 2030,
    Chipotle 8-10% unit growth.

  Optionally, the targets can be cut by each company's record of meeting its guidance.
- **Assumptions:** global defaults, per-company overrides and CLI flags, all stored with the result.

**Later models, one at a time, each with known-answer tests:** value-driver formula (growth and ROIC), residual
income, dividend discount, earnings power value, and multiples against each stock's own history and its peers.

## Phase 4: peers

`finstock compare MCD SBUX CMG` and `api.compare`: one table with growth, margins, ROIC, leverage, multiples,
implied growth and track record, in both lease views. Periods are aligned to the latest fiscal year and to trailing
twelve months at a common date, since Starbucks' year ends in September.

## Phase 5: the API for the emfin dashboard

Each phase ends with `api.get_*` functions built for plotting:

- time series with dates as the index;
- event markers (release, guidance and target dates with their type and text);
- scenario and sensitivity tables;
- the lease view as a column, so the dashboard can switch between the two.

The shapes stay stable and are documented. A small fixture test per function makes sure a change in finstock can't
silently break the dashboard.

## Phase 6: signal and backtest

- **Point-in-time data:** done (the `as_of` views).
- **The signal:** a fixed rule written down before any testing, combining:
  - valuation: implied growth against the company's targets and history, in both lease views;
  - quality: the ROIC trend;
  - the guidance record;
  - momentum.

  The output is buy, hold or sell per stock and date, plus the score behind it, so every signal can be explained.
- **Backtest:** monthly decisions, long or flat (no short selling), transaction costs included. Compared against
  buy-and-hold of the same stock, SPY, an equal-weight mix of the companies, and random signals. Reports return,
  volatility, Sharpe ratio, maximum drawdown, hit rate and turnover. Each model's signal is tested alone and in
  combination.
- **Guard against overfitting:** tune on the early years and judge only on later years never used for tuning; few
  parameters; the result of every variant tried is kept, not just the best.
- **Output:** `api.get_signals`, `api.get_backtest`.

**Limit:** three stocks over about 18 years give few independent decisions. A good result could be luck, and the
backtest reports how likely that is. Each new company widens the test.

## Phase 7: emfin integration

Move finstock into the emfin workspace, replace the CSV storage with a findb repository (point-in-time versions
built in), add the API routes, and build the dashboard on the `api.get_*` outputs.

## Open defaults (none blocks the next phases)

| Decision | Default | Alternative |
|---|---|---|
| Discount rate | 10-year Treasury + beta against SPY x 5% premium | a fixed rate per company |
| Horizon | 10 years, fading to 2.5% terminal growth | other values |
| Share-based pay | subtracted from cash flow | ignored |
