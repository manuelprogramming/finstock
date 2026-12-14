# finstock

Single-stock analysis built from a company's own publications instead of a paid financial database.
Each company gets its own crawler plugin. Downloaded documents are archived as-is, the numbers are extracted with
full provenance (document, XBRL tag, filing date), checked, and turned into statements and analyst metrics.

Built to move into the emfin uv workspace later (same Python, ruff and pytest conventions; public API in
`finstock/api.py`).

The plan for the analysis step (phases 0-7 and their status) is in [ROADMAP.md](ROADMAP.md).

## Quick start

```bash
uv sync
export FINSTOCK_USER_AGENT="finstock your.name@example.com"   # SEC requires a contact address
uv run finstock crawl MCD --since 2016-01-01   # 10-K/10-Q filings and amendments -> data/MCD/raw + manifest.json
uv run finstock crawl MCD --source edgar-8k --since 2016-01-01   # earnings releases, investor updates (8-K exhibits)
uv run finstock crawl MCD --source wayback     # IR documents (decks, annual reports) via the Wayback Machine
uv run finstock import MCD ~/Downloads/deck.pdf --url <where it came from>   # a document downloaded by hand
uv run finstock crawl SBUX --source ir --recheck   # fetch archived IR documents again; keep changed versions
uv run finstock extract MCD                    # XBRL -> facts.csv + segments.csv, release KPIs -> kpis.csv (--changes)
uv run finstock validate MCD                   # accounting identities, quarter sums, SEC cross-check
uv run finstock restatements MCD              # values a later filing changed: first report against today's (--kpis)
uv run finstock show MCD --metrics             # annual statements + metrics (add --quarterly)
uv run finstock show MCD --quarterly --kpis    # comparable sales, systemwide sales, restaurants (add --countries)
uv run finstock show MCD --segments           # revenue, operating income, capex, ... per business segment
uv run finstock show MCD --quarterly --results # release tables: revenues, margins, currency effects by segment
uv run finstock show MCD --guidance            # outlook (capex, tax rate, margin, ...) against reported results
uv run finstock show MCD --notes               # 10-K notes: debt, leases, share-based pay, taxes, employees, schedules
uv run finstock show MCD --quality             # ROIC in both lease views, growth split, unit economics, guidance record
uv run finstock show MCD --market              # returns, trend, vs SPY and peers, beta, valuation bands, event reactions
uv run finstock show MCD --implied             # reverse DCF: the growth the price implies, sensitivity, history
uv run finstock search MCD "loyalty" --kind transcript   # text of every archived document (filings, decks, letters)
export TIINGO_API_KEY=...                      # free key from tiingo.com (prices)
uv run finstock market MCD                     # daily prices (Tiingo), US Treasury yields, ECB EUR/USD and euro yields
uv run finstock prices-import MCD ~/Downloads/mcd_us_d.csv   # Stooq CSV downloaded by hand, to cross-check prices
uv run finstock show MCD --valuation           # market cap, P/E, EV/EBITDA, FCF and dividend yields (add --quarterly)
```

From Python (this is the interface emfin will use):

```python
from finstock import api

api.get_financials("MCD")  # concept x fiscal year (FY2007..FY2025)
api.get_financials("MCD", "quarterly")  # concept x quarter (Q4 and cash-flow quarters derived from YTD)
api.get_metrics("MCD")  # margins, FCF, net debt / EBITDA, restaurant margins, ...
api.get_benchmark("SPY")  # S&P 500 ETF daily prices (beta, relative strength)
api.get_facts("MCD")  # every value with source URL, XBRL tag, filing date and notes
api.get_financials("MCD", as_of="2019-03-01")  # point in time: only what was filed by then (every get_* has as_of)
api.get_restatements("MCD")  # first report against the latest, per concept and period ("kpis" for the KPIs)
api.get_kpis("MCD")  # (kpi, segment) x quarter: comparable sales, systemwide sales growth, unit counts, ...
api.get_kpi_facts("MCD")  # every KPI value with its source document and filing date
api.get_segments("MCD")  # (concept, segment) x year: revenue, operating income and margin, capex, assets, ...
api.get_segment_facts("MCD")  # every segment value with its source filing
api.get_guidance("MCD")  # every outlook statement: item, target year, low/high, the sentence and its report
api.get_guidance_vs_actual("MCD")  # first and latest guidance per item and year, revisions, actual, within/above/below
api.get_notes("MCD")  # 10-K notes: debt fair value, leases, share-based pay, tax split, employees
api.get_schedules("MCD")  # (debt | lease | rent, year 1..5 / after 5 / total) x fiscal year
api.get_note_metrics("MCD")  # lease-adjusted leverage, debt due in 2 years, FCF after SBC, cash tax rate, ...
api.get_valuation("MCD")  # price, market cap, EV, P/E, EV/EBITDA, yields vs the 10-year Treasury, EUR figures
api.get_prices("MCD")  # daily open, high, low, close (traded and adjusted), dividends, splits (Tiingo)
api.get_rates()  # daily treasury_3m/2y/10y/30y, euro_aaa_10y, eur_usd
api.get_implied("MCD")  # reverse DCF in both lease views: implied growth, WACC, assumptions, flags
api.get_implied_history("MCD")  # the same on every 10-K filing day since FY2010, as known that day
```

## Sources

| source  | what                                                              | status for MCD |
|---------|-------------------------------------------------------------------|----------------|
| `edgar` | 10-K / 10-Q as filed with the SEC (the documents the IR site links to), with their XBRL | working, FY2007-today |
| `edgar-8k` | 8-K exhibits (EX-99): earnings releases and supplements (item 2.02), investor updates and other releases furnished under Reg FD (item 7.01) | working, 2016-today |
| `ir`    | the company's investor-relations site: annual reports, investor releases, presentations (PDF) | **blocked**: the site refuses automated clients |
| `wayback` | the same IR documents as archived by the Internet Archive's Wayback Machine | working, 119 documents (2015-today) |
| `manual` | documents you download yourself and add with `finstock import` | for what the others miss |

McDonald's IR site (corporate.mcdonalds.com) sits behind bot protection that refuses automated clients on every
network, home connections included: even `robots.txt` answers 403. finstock does not try to get around that.
Instead, `wayback` lists the PDFs the Wayback Machine has archived under the site's document folder
(`IrSite.document_prefixes`), classifies them with the same link rules as `ir`, and downloads the archived bytes
unchanged. Each document keeps its original IR URL as its identity (the snapshot URL is recorded as `fetch_url` in
the manifest), so documents are never stored twice across sources. For MCD it finds 119 documents: annual reports,
earnings releases and supplements, dividend releases, investor overview decks (several a year since 2024), the 2020
and 2023 investor update material, the 2026 Investor Day slides, and meeting transcripts. The Wayback Machine has gaps, and
new documents show up after a delay of anywhere from days to months, depending on when someone archives them. For
anything missing or needed right away, download it in a browser and run `finstock import MCD <file> --url <its IR
address>`. The kind and period are guessed from the file name (override with `--kind`, `--period-end`); with
`--url`, later `wayback` runs skip the document. Without `--url`, the document is keyed by its content hash.

Some captures are cut off: the Wayback Machine stored only the first 1 or 5 MB of eight MCD PDFs (annual reports
2013-2025, one deck). A PDF without its end-of-file marker counts as incomplete: `wayback` tries the URL's other
captures, newest first, and keeps the first whole one; the next run re-checks any it could not replace. All eight
had a whole capture. Imported files are never replaced.

The `edgar-8k` source covers what the IR site would add for every SEC filer. For MCD (2016 onwards) it finds 116
exhibits: every quarterly investor release with its supplemental information, and the releases from each investor
event (2017 growth plan, 2020 "Accelerating the Arches", 2023 and 2026 investor updates) with their headline targets.
McDonald's does not file its investor-day slide decks; those exist only on the IR site. Each run requests one filing
index per 8-K (about 120 for MCD since 2016).

## How it works

```
finstock/
  api.py            public read-only interface (no network)
  cli.py            finstock crawl | import | market | prices-import | extract | validate | restatements | show |
                    search | list
  pipeline.py       crawl -> archive -> extract -> store (the only module mixing I/O and parsing)
  plugin.py         CompanyPlugin base class + concept mapping loader
  rules.py          KPI relations a plugin declares for `validate` (segments / parts add up, flows explain a count)
  concepts.toml     canonical concepts -> US-GAAP tags (in order of preference)
  parse/            pure: ixbrl.py (inline XBRL and XBRL instances), normalize.py (statements), links.py,
                    tables.py (HTML tables with their headings), kpis.py (KPI records, restatements, wide tables),
                    guidance.py (outlook ranges vs results), market.py (prices, rates, valuation),
                    text.py (document text, paragraphs, search), notes.py (10-K schedules and note metrics),
                    words.py (numbers and dates in words), changes.py (what an extract changed),
                    versions.py (restatements: first report against the latest)
  crawl/            I/O: http.py (polite fetcher), archive.py, edgar.py, irsite.py, wayback.py
  validate/         pure checks, one module each: statements.py (identities, quarters, SEC cross-check, segments),
                    kpis.py (plugin rules, restatements, release results), market.py, guidance.py, notes.py,
                    coverage.py (periods without a core KPI or guidance)
  analysis/         metrics.py (margins, FCF, net debt), leases.py (lease debt, estimated before ASC 842),
                    quality.py (returns on capital, growth split, unit economics, guidance track record),
                    behaviour.py (market behaviour: returns, trend, beta, valuation bands, event reactions)
  valuation/        model plugins: inputs.py (the point-in-time bundle, the result), dcf.py (discounting,
                    terminal value, WACC, bisection solver), reverse_dcf.py (the first model)
  store.py          facts.csv, segments.csv, kpis.csv, guidance.csv, documents.csv + text/,
                    and every filed version: fact_versions.csv, segment_versions.csv, kpi_versions.csv
  companies/mcd/    plugin.py (CIK, IR site rules, restaurant-margin metrics), mapping.toml (mcd:* tags),
                    kpis.py (quarterly supplement tables; 10-K text: openings, debt maturities, employees),
                    guidance.py (outlook sentences, investor-update targets), checks.py (KPI rules, systemwide
                    sales cross-check, its own guidance items)
  companies/sbux/   plugin.py (September year end, 2015 split, IR sitemap, known differences), mapping.toml,
                    kpis.py (release tables and prose: comparable sales, store data; 10-K text: employees),
                    guidance.py ("Fiscal 20XX Targets / Guidance" sections of the releases, investor-day
                    targets)
  companies/cmg/    plugin.py (2024 split, SEC and Wayback sources, KPI rules, coverage, known differences),
                    mapping.toml, kpis.py (restaurant data tables and highlights; 10-K text: employees),
                    documents.py (archived IR documents named from their first page),
                    guidance.py (release "Outlook" sections, long-term unit growth target)
```

Net debt (`get_metrics`) is financial debt (long-term debt plus current maturities) less cash and short- and
long-term investments in securities (`short_term_investments`, `long_term_investments`: held-to-maturity and
available-for-sale securities first, the broader `LongTermInvestments` line last). A company that tags no debt in
any period has none: Chipotle has had no borrowings, so its net debt is its cash and investments, negative (-$1.2B
in FY2025). `get_note_metrics` adds the lease liabilities for the lease-adjusted view. `validate` leaves the
investment balances out of the year-on-year outlier check: held-to-maturity bonds mature and are rebought.

Extraction rules worth knowing:

- Only company-level facts (no XBRL dimensions, or only a standard axis's own `us-gaap:...Domain` member, which by
  XBRL convention is the total) feed the statements; facts on the business-segments axis alone
  go to `segments.csv` (see Business segments).
- The same period appears in several filings. The preferred tag wins, then the most recent filing, so restated
  figures replace the originals.
- Quarterly flows not reported directly (fourth quarter, most cash-flow quarters) are year-to-date differences.
  If a directly reported quarter comes from an older filing than the year-to-date values, the derived value wins;
  this keeps restated years consistent (McDonald's restated 2019 revenues in 2020). A small revision a company
  makes without restating the quarter stays visible as a `Q1+Q2+Q3 = 9M YTD` warning: in 2026 McDonald's filed
  Q1 capex of $682M, but its Q2 10-Q (six months $1,516M less Q2 $831M) implies $685M, and its Q3 10-Q implies a
  first half of $1,517M, so the filed quarters sum to $2,397M against nine months of $2,401M. Investing cash
  flow moves by the same amounts.
- Filing errors are repaired and noted in `facts.csv` (`note` column): McDonald's tags its share counts in millions
  without a scale (716.4 instead of 716,400,000); SEC's own dataset carries the same error.
- If a company reports only the parts of a line item, a mapping can declare `components` that add up to it
  (McDonald's SG&A 2020-2023, company-operated expenses before 2024).
- Where filings give a tag and period the same amount with both signs, the sign most filings give wins (a tie keeps
  the latest filing), noted in `facts.csv`. Chipotle's FY2020 10-K tags its 2018 and 2019 tax lines with the wrong
  sign and its own 2020 tax benefit as an expense; the other 10-Ks agree with each other. The same rule fixed one
  McDonald's value: equity at 2018-03-31 is -$4.72B in two 10-Qs and +$4.72B in a third.

### Filed versions and point-in-time data

`extract` keeps every value each document gave, with its filing date: `fact_versions.csv`, `segment_versions.csv`
and `kpi_versions.csv`. `facts.csv`, `segments.csv` and `kpis.csv` are the latest view of them (the rules above), so
a restatement replaces the original there but the original stays in the versions. `guidance.csv` already keeps
every statement with its report.

- **Point in time.** Every `api.get_*` takes `as_of` (an ISO date): the data as known at the end of that day, built
  only from documents filed by then, as they first reported it. Prices and rates stop at that day too.
  `get_valuation(..., as_of=...)` is what a backtest needs: no later restatement or later filing leaks into a
  past decision. Adjusted closes keep today's adjustments, so point-in-time models use `close`.
- **Restatements.** `finstock restatements MCD` (`--kpis`, `--item revenue`) and `api.get_restatements` set the
  first reported value of every period against today's, with both filing dates and `change`. Rounding is not
  counted. A sign error in one filing that a later one sets right is listed separately (`--signs`). `validate`
  prints the counts. MCD has 32 restated facts, among them 2018-2019 revenue and costs (restated in 2020-2022),
  and 21 restated KPIs. SBUX has 64 (SG&A 2018-2019, cash-flow lines), CMG 10 (2014 balance sheet, 2016-2018
  cash flow).
- **Amendments.** `crawl` fetches 10-K/A and 10-Q/A with the original filings. An amendment carries the
  original's period, so its facts are later versions of the same values: a full amendment that restates the
  statements wins, and one that only adds Part III or exhibits changes nothing. As of December 2026 the three
  companies filed none since XBRL began, except Starbucks' 10-Q/A for Q1 FY2024. That amendment only adds the
  officers' trading plans (Item 5) and repeats the cover share count.
- **Documents changed in place.** SEC filings and Wayback captures never change: a filing is corrected by an
  amendment. A company website can replace a document at the same URL. `crawl --source ir --recheck` fetches
  every archived website document again, compares the text (markup and whitespace do not count), and archives a
  changed document as a new version. The new version is dated the day the change was found, the earliest day it
  is known to have been public, and the old one stays in the manifest marked `replaced`. `extract` reads KPIs from
  both versions. Guidance is read from the current version only.

XBRL comes in two forms. Since mid-2017 the numbers are tagged inside the 10-K/10-Q document itself (inline
XBRL). From 2009 to mid-2017 the document is plain HTML and the numbers are in a separate XBRL instance document
(`EX-101.INS`, an `.xml` file) filed with it. The `edgar` source archives both: for each filing without inline XBRL
it reads the filing's index page and adds the instance. `extract` then reads the instance in place of the HTML
document. Both forms give the same facts, so mapping, checks and metrics are the same for every year.

Current MCD result: 70 filings parsed (the FY2009 10-K to today; filings before 2009 have no XBRL),
FY2007-FY2025 income and cash-flow statements (complete balance sheets from FY2008), quarterly from 2008Q1 to
2026Q3. The statement checks in `validate` give 1,303 ok, 0 failed, and the SEC cross-check agrees for every year
from FY2007. The 56 warnings are the share-count scaling above (10), two $4M rounding differences, and real
year-over-year swings (44), such as the 2007 Latin America impairment and the debt-funded buybacks of 2015.
McDonald's 2007 net income includes $60M from discontinued operations (Boston Market), which the
net-income check takes into account.

## Operating KPIs

The statements say little about how the restaurants are doing. The figures McDonald's leads with are in the
supplemental information attached to each quarterly earnings release (8-K item 2.02, exhibit 99.2), as HTML
tables. `extract` reads them into `kpis.csv` next to `facts.csv`:

| KPI | by | periods |
|---|---|---|
| comparable sales growth (and guest counts where given) | segment | quarter, year-to-date |
| systemwide sales growth, reported and in constant currency | segment | quarter, year-to-date |
| franchised sales ($) | segment, ownership type | quarter, year-to-date |
| units (restaurants): `units`, `units_franchised`, `units_company_operated`, ... | segment, country, ownership type | quarter end |
| units (restaurants) opened and closed (`units_opened`, `units_closed`, from the 10-K text) | company | year (2001 to today) |
| comparable sales, systemwide sales growth (monthly releases, 2007-2015) | segment | month |

Each value keeps its document and filing date. Growth rates are fractions, sales in dollars. Segments keep their
own keys across McDonald's reorganisations (`us`, `iom`, `idl` since 2019; `ilm`, `hgm`, `fm` from mid-2015;
`europe`, `apmea`, `occ` before), so old and new segments never mix; `total` is the whole company and
`iom/France` a country. A table is recognised by the heading above it ("COMPARABLE SALES"), and its columns by its
header ("Quarters Ended | Nine Months Ended", one-month columns until 2015 and in 2020, a heading per column in
Q1 2020), not by position. Every report repeats last year's figures as its comparison column, so most values come
from two reports: the later one wins, and if it differs the value is noted as restated.

For MCD: 5,435 values from 67 supplements (2009 to today; older reports use layouts the reader does not handle).
`validate` adds 912 checks: segments add up to totals, franchised plus company-operated restaurants add up to all
restaurants, franchise types add up, and systemwide sales growth matches franchised sales (release) plus
company-operated sales (10-K/10-Q) within a point. All pass. The 19 warnings are restatements, all real:
McDonald's restated its 2017 comparable sales when it changed how it treats hyperinflationary markets (2018), its
2021 restaurant counts, and some 2010 country counts.

Until mid-2015 McDonald's also reported sales every month, in an investor release (8-K item 7.01, filed as
`exhibit` or `press_release`): comparable sales by segment, and from 2010 systemwide sales growth as reported and in
constant currencies. `extract` keeps the month's own figures (`months` = 1); last year's appear in the release a
year earlier, and the year-to-date ones repeat the supplements. The quarter's last month has no release of its
own: it is the first column of the supplement's comparable sales table, which is read too. That gives every month
from January 2007 to June 2015 except the quarter-end months of 2007-2008 (their supplements predate the reader):
94 months of comparable sales, 52 of systemwide sales growth. Restaurants opened less closed match the change in the
restaurant count in 14 of the 16 years with counts. The two warnings are FY2025 (off by one restaurant) and FY2020: the
10-K says 977 restaurants opened and 643 closed (+334), while its own year-end counts go from 38,695 to 39,198
(+503). The 2021 10-K repeats both figures unchanged and no filing explains the 169.

### Segment results from the releases

The same supplements break down the results by segment, every quarter, with more detail than the 10-K/10-Q.
`extract` reads these tables into `kpis.csv` too (`show --results` lists them):

| table | values, by segment unless noted | periods |
|---|---|---|
| revenues | company-operated sales, franchised revenues, their sum; other revenues and total revenues (company) | 2009- |
| restaurant margins | franchised and company-operated margins ($; as % of the revenues they come from until 2019) | 2009- |
| SG&A, operating income | $ by segment (SG&A in fourth-quarter reports); operating margin (company, from 2019) | 2009- |
| % change excluding currency translation | for each of the above (`..._growth_cc`) | 2010- |
| impact of foreign currency translation | effect on revenues, margins, SG&A, operating income, net income, EPS (company) | 2010- |
| company-operated costs as % of sales | food & paper, payroll & benefits, occupancy & other (company) | 2009-2019 |

Each section has a table for the quarter, then one without a heading for the year-to-date; a table without a heading
belongs to the section above it, unless that section is a reconciliation or other income table, which are not read.
From 2019 the reports show other revenues apart, and "Total revenues" by segment becomes franchised revenues plus
company-operated sales (`restaurant_revenues`). Since 2019 they leave the company-operated margin of the
developmental licensed markets blank; it is not derived.

The 2007-2009 supplements still have Latin America and Canada as segments and other ownership types. From them only
the company totals of comparable sales and restaurants are read (`EARLY_KPIS`), for the report's own period: the
total row is labelled "McDonald's Restaurants" in 2007.

For MCD: 9,030 values from the same 67 supplements. `validate` adds 2,287 checks. Within each report, segments add
up to the total (when every segment is given), franchised plus company-operated add up, and the operating margin
is operating income over revenues. Against the filings, 1,184 release figures (revenues, operating income, sales,
SG&A, company and segments) equal the 10-K/10-Q values to $1M. The 23 that differ are warnings: in 2020
McDonald's moved some income to other revenues and recast 2019 revenues by segment in its filings, while the 2019
releases keep the original figures. The 2019 total revenues restated in the 2020 releases (7 more warnings) are the
same change.

Other companies: implement `CompanyPlugin.extract_kpis` (and set `kpi_kinds`) with the helpers in
`parse/tables.py` and `parse/kpis.py`; release layouts differ too much for one generic reader.

## Guidance

The quarterly supplements end with an "Outlook" section: bullets in stable wording such as "The Company expects
2025 capital expenditures to be between $3.0 and $3.2 billion". `extract` reads them into `guidance.csv`, one row per
report and item, so every revision during the year stays visible. Each row has the target year, a low and a high
(percentages as fractions, money in dollars, restaurant counts as numbers), the qualifier and the sentence itself.
The figures are read like this:

| Wording | low .. high |
|---|---|
| "between $2.2 and $2.4 billion", "31%-33%", "1.5 to 2 percentage points" | 2.2bn .. 2.4bn, 31% .. 33% |
| "about / approximately / nearly 45%" | 45% .. 45% (counts as met within ½ point, 2.5% for dollars, 5% for counts) |
| "greater than / more than / over 90%" | 90% .. open |
| "in the low-to-mid 40% range", "mid-to-high", "the 90% range" | 40% .. 46%, 44% .. 49%, 90% .. 99% |
| "relatively flat", "increase slightly" | 0 .. 0, 0 .. 2% |
| "decrease about 1% to 3%" | -3% .. -1% |
| "at the high end of the existing 31%-33% range" | 33% .. 33% |

The year comes from the sentence ("full year 2025"), else from the section ("2020 Outlook", "future results for
2021"), else from the report: a fourth-quarter report speaks about the next year, the others about the current one.
Statements about part of a year ("tax rate for the fourth quarter") and adjusted figures ("Excluding restructuring
charges, ...") are left out.

For MCD that is 518 statements from 70 supplements, 2006 Q4 (the outlook for 2007) to today (2015 Q1, Q3 and 2016 Q4
have no figures). A clause after "while" speaks of another item ("interest expense in 2008 to increase approximately
35%, while 2008 interest income is expected to decrease ...") and is cut off.
The investor updates add 20 long-term targets from
their "Financial Targets" tables: 2023 (preliminary 2024 guidance, and "average, annual long-term targets beyond
2024", read as 2025-2027) and 2026 ("by 2030"). Rows without a figure ("Continued expansion") or with a relative one
("Sequential increases of about $300-$500 million") are left out. Items and the results they are compared with:

| Item | Reported value |
|---|---|
| capex, tax rate, operating margin, FCF conversion | the 10-K (`capex`, metrics `tax_rate`, `operating_margin`, `fcf_conversion`) |
| SG&A growth in constant currencies (2010-2021) | the release KPI `sga_growth_cc` (FY2011 from the Q4 text: "increased 3% (flat in constant currencies) for the year") |
| SG&A as % of systemwide sales (2021-) | SG&A / (franchised sales + company-operated sales) |
| interest expense growth | interest expense over the prior year |
| net restaurant additions (2010-2018, 2023-) | change in total restaurants |
| net unit growth (targets 2024-2027) | change in total restaurants, as a % |
| restaurants at year end ("targeting 50,000 global units") | total restaurants |
| restaurant openings | the 10-K: "In 2014, the Company opened 1,298 traditional restaurants and 18 satellite restaurants (...), and closed ..." (traditional plus satellite, as in the outlook) |
| net unit growth contribution to systemwide sales growth | systemwide sales growth (cc) less comparable sales: an approximation, from growth reported in whole percents, so it counts as met within a point |

`show --guidance` and `api.get_guidance_vs_actual` list the first and latest guidance per item and year, how often it
changed and whether the result fell within the latest range. Over the 132 item-years reported so far, 79 results
were within the latest guidance and 64 within the first. The tax rate (15 of 19), operating margin (5 of 5), SG&A
as % of sales (5 of 5) and restaurant openings (10 of 13) land in range; unit growth does too (15 of 16), but with
its wide tolerance that says little. Capex rarely does (2 of 19): it is guided as a point ("approximately $2.4
billion") and misses by more than 2.5% in either direction. Net additions fell short in most years to 2018 (8 of
18 overall) and met the guidance since 2023. A target year that moves shows as two rows: 50,000 restaurants was
"by 2027" in the 2023 investor update and "by the end of 2028" in the 2026 outlooks. `validate`
checks that each statement reads as a plausible range for a year the report could be speaking about; it caught an
early version taking the year from an introduction ("challenges faced in 2013 to persist in 2014").

Other companies: implement `CompanyPlugin.extract_guidance` (and set `guidance_kinds`), picking the sentences and
their year, and use `parse.guidance.parse_range` for the figures.

## Document text and search

The tables cover the figures; the rest of what McDonald's says (transcripts, CEO letters, decks, the text of the
filings) is kept as plain text. `extract` stores every archived document's text once per content in
`text/<sha256>.txt` (PDF pages separated by form feeds; HTML as paragraphs) and indexes it in `documents.csv` with
its pages, characters and a note where the text is missing or thin. For MCD: 550 documents, 7,491 distinct pages.
The 34 XBRL data files have no text of their own (the filing's HTML is archived separately), and four PDFs are
mostly pictures (two 2021-2022 earnings release PDFs, the 2026 Investor Day supporting slides, the "McTrip" slides);
there is no OCR. Two older annual reports carry permission-only encryption (an empty password), which `pypdf`
opens like any viewer does.

`finstock search MCD "<regex>"` (`--kind transcript`, `--since 2024-01-01`) and `api.search_documents` return each
match with its date, document, page and some context, newest first; a PDF archived under several URLs is searched
once. Searching is how the 2026 outlook phrasing ("approximately 2,100 net restaurant additions in 2026, targeting
50,000 global units by the end of 2028") was found and added to the guidance reader.

## Notes to the statements

The 10-K notes carry what a valuation needs beyond the statements: when the debt falls due, how large the leases
are, what share-based pay costs, and how much tax is paid in cash. Most of it is XBRL-tagged, so it is mapped like
the statements (`concepts.toml`, statement groups `debt`, `leases`, `sbc`, `tax`, `schedule`) but kept out of
`get_financials` and the statement checks. `show --notes` prints it; from Python `get_notes`, `get_schedules` and
`get_note_metrics`.

| note | figures | MCD years |
|---|---|---|
| debt | fair value, commercial paper, interest paid | FY2007-2025 (fair value FY2020-; CP FY2023-) |
| leases | lease liabilities, right-of-use assets, discount rate, rent paid (lessee) and received (lessor) | FY2008-2025 (balances FY2019-) |
| share-based pay | expense (before and after tax), unrecognised cost, options outstanding | FY2007-2025 |
| tax | current / deferred by U.S. federal, state, foreign; taxes paid; pretax income U.S. / foreign; unrecognised benefits | FY2008-2025 |
| employees | Company and Company-operated restaurant staff at year end (10-K Item 1 text) | FY2002-2025 |
| schedules | debt principal, lease payments and rent receivable due in years 1-5 and after | debt FY2003-, leases FY2010-, rent FY2010- |

Things to know:

- **Debt maturities come from the text.** The financing note states them in one sentence ("... for 2023 debt
  balances ... (in millions): 2024–$2,192.4; ...; Thereafter-$24,439.3"), back to FY2003. The FY2023 XBRL tags are
  shifted by a year (the year-two tag holds 2024, the after-five tag holds 2028; the $24.4bn thereafter is not
  tagged), so `get_schedules` uses the text, and `validate` warns where tags and text disagree (FY2023 only).
  Year 1 is often $0: McDonald's reclassifies short-term obligations as long-term, backed by its credit line.
- **Leases.** Balances start with ASC 842 in FY2019 (earlier filings tag a zero asset and the 1 January 2019
  opening liability, which are dropped). From FY2023 `lease_liabilities` is McDonald's own total including finance
  leases ($2.4bn of $14.8bn in FY2025); the payment schedule is operating leases only (ASC 840 "future minimum
  payments" before FY2019). The FY2019 10-K tags year 1 as "remainder of the fiscal year", the FY2020-21 rent
  schedule with the axis's domain member; both are read. The FY2011 rent schedule is not tagged.
- **Employees** are the Company's own (about 150,000 since FY2022, down from 465,000 in FY2006 as restaurants
  were refranchised), not the two million in franchised restaurants. Until FY2005 the 10-K gives the year's
  average, noted on the value.
- `validate` checks that current + deferred tax equals the tax expense, the federal / state / foreign parts add up,
  U.S. + foreign pretax income equals pretax income, each schedule adds up to its total, and the scheduled debt is
  within 5% of the balance sheet debt (before fair value adjustments and debt costs).

Metrics (`get_note_metrics`): net debt + lease liabilities and its ratio to EBITDA (3.75x in FY2025 against 2.7x
without leases), debt due within two years, rent received / rent paid (6.4x: McDonald's is a landlord), share-based
pay as % of revenue (0.6%) and of FCF (2.3%) and FCF after it, cash tax rate (taxes paid / pretax income: 24.7% in
FY2025 against a book rate of 21.4%), current tax as % of the tax expense, foreign share of pretax income, and
interest paid / interest expense.

## Business segments

The 10-K and 10-Q segment notes are tagged in XBRL with the business-segments axis. `extract` keeps the facts
whose only dimension is a segment of that axis and stores them in `segments.csv`. For MCD that is 1,322 values,
FY2008 to today: revenues, operating income, depreciation and amortization, capital expenditures, total assets and
goodwill (from FY2009) every year; company-operated sales and franchised revenues for FY2016-FY2018; and, from
FY2022, company-operated restaurant expenses, franchised occupancy expenses and SG&A. `api.get_segments` adds
operating margin per segment.

The plugin maps the members to the same segment keys as the KPIs (`CompanyPlugin.segment_key`; McDonald's member
names vary between filings, e.g. `mcd:USMarketMember` and `mcd:U.S.MarketMember`). A reorganisation recasts the
prior years into the new segments, so each concept and period takes all its segments from the latest filing that
reports it. Segments then never mix structures, and FY2013-FY2014 show the 2015 structure while FY2008-FY2012 keep
Europe, APMEA and Other Countries & Corporate. `validate` checks that the segments of each period add up to the
company total: 386 checks, all within rounding.

## Market data and valuation

Prices and rates are not in the company's publications, so they come from outside providers, kept apart from the
reported data (`prices.csv` per ticker; `_market/rates.csv` and `_market/benchmarks.csv` shared). `finstock market
MCD` downloads:

| data | provider | access |
|---|---|---|
| daily prices: open, high, low and close, the same adjusted for splits and dividends, volume, dividends, splits | Tiingo | free API key in `TIINGO_API_KEY` |
| the same for the benchmark SPY (S&P 500 ETF), for beta and relative strength (`api.get_benchmark`) | Tiingo | the same key |
| US Treasury par yields: 3-month, 2-, 10- and 30-year | US Treasury (home.treasury.gov) | no key; completed years cached |
| EUR/USD reference rate, euro area AAA 10-year yield | ECB data portal | no key |

The Tiingo key goes in the request's Authorization header, never in a URL. Tiingo's free terms allow personal use
only: `data/` is git-ignored, so prices never reach the repository. Stooq is a second price source for checking,
but its robots.txt allows no automated clients, so finstock does not download from it. Download the CSV in a
browser (stooq.com, symbol `mcd.us`, "Download data in csv file") and add it with `finstock prices-import`. The ECB's
certificate chains to a root that Python's bundled CA file lacks; the fetcher verifies against the operating
system's trust store (`truststore`) instead.

`show --valuation` / `api.get_valuation` pair each period end with the last close on or before it:

- shares outstanding from the cover of that period's 10-K/10-Q (dated a few weeks after the period end), market
  capitalisation, and enterprise value (market cap + net debt);
- P/E on diluted EPS, EV/EBITDA, FCF yield, dividend yield (dividends with ex-dates in the trailing year);
- earnings yield against the 10-year Treasury yield, one-year total shareholder return (adjusted closes);
- price and market cap in euros at the ECB rate.

Quarterly columns use trailing-twelve-month net income (diluted EPS is not reported for fourth quarters), EBITDA
and FCF. `validate` adds the market checks: Tiingo
against an imported Stooq file, year by year (Stooq adjusts its closes; the check finds whether for splits only or
also for dividends); Tiingo dividends against the dividends declared per share in each 10-K; gaps in the price
series and daily moves over 25%; each day's high and low bounding its open and close (for candlestick charts;
price files saved before December 2026 have the close only until `finstock market` runs again); and plausible ranges for every rate series. For MCD the dividends agree to the
cent in every year from FY2007 to FY2025; the one gap is the market closure after 11 September 2001. Against a
Stooq file, 2001 to today agree year by year (99.2-100% of days within 0.5%; Stooq adjusts for splits and
dividends). 2000 does not: Tiingo has a $0.46875 dividend on 13 September 2000 that McDonald's did not pay (its 2000
dividend was the $0.215 annual one in November), so Tiingo's adjusted closes before that day are 1.7% low. Traded
closes, and so the valuation, are unaffected; only total returns measured from before that date are.

A website document listed without a date is dated by `extract` from its own header, when it has one of the known
formats: an IR news release ("NEWS RELEASE <headline> 9/13/2022"), a FactSet transcript ("... CallStreet, LLC
13-Sep-2022"), an event transcript ("11 - 02 - 2023 ..."), an event transcript's title line ("Investor Day January
29, 2026") or a call cover page ("Date: March 16, 2022"). Only the start of the first page counts, and a date more
than about 18 months from the document's period is ignored. These documents carry the note "date read from the
document" in `documents.csv`, and guidance read from them takes the same date, so it also appears in `as_of` views.
For Starbucks this dates 66 documents, mostly transcripts.

## Business quality

`show --quality` and `api.get_quality` (metric x fiscal year) use the reported figures only: no prices, no
assumptions. `as_of` gives the table as it could have been built on that day.

- **Returns in both lease views.** Rent in cash flow: NOPAT is operating income after tax at the effective rate
  (bounded to 0-50%), over invested capital (equity + net debt, averaged over the year). Lease-adjusted: operating
  income plus the interest part of rent, over invested capital plus lease debt. Also shown: return on new capital
  (3-year change in NOPAT over 3-year change in capital, only when capital grew 5% or more) and the reinvestment
  rate (change in capital over NOPAT).
- **Lease debt before ASC 842** (`analysis/leases.py`) is the present value of the 10-K lease payment schedule at the
  first reported discount rate, flagged in the table. Where both exist it is within about 1% of the reported
  liability for Chipotle and Starbucks. For McDonald's it is lower ($9.4B for FY2018 against $13.4B reported for
  FY2019), because the ASC 842 liability counts renewal options the old schedule left out. Read McDonald's
  lease-adjusted returns across 2018/2019 with that step in mind.
- **Growth split.** Sales growth = (1 + comparable sales) x (1 + growth in average units) x (1 + remainder) - 1. The
  remainder holds currency, refranchising and new units selling below the average, and a large one also points at
  a reading error. Sales are revenue, except for McDonald's: its revenue is mostly rent and royalties, so the plugin
  gives systemwide sales (`CompanyPlugin.system_sales`). Its remainder is currency in strong-dollar years (-8.6% in
  FY2015). Starbucks gives no full-year comparable sales from FY2025, so the four quarters' average stands in
  (marked; it is -2.25% for FY2024 against the reported -2%). Its FY2026 remainder (-5.8%) is China:
  Boyu Capital took 60% of the China retail business in Q3 FY2026, which left the consolidated revenue (FY2026 10-K).
- **Unit economics.** Sales and operating income per average unit, capex per unit opened, and the company's own
  average unit sales where it reports them: Chipotle's computed sales per restaurant are within 0.5-3.5% of its
  reported average.
- **Guidance track record** (`api.get_guidance_record`): per item, the years with a result, the share within the
  latest and the first guidance, the median miss against the latest midpoint, and how often guidance was raised,
  cut or left alone. Overall, Chipotle's results fell within the latest guidance 69% of the time, McDonald's 60%
  and Starbucks' 32%.

Starbucks' invested capital is small, so its ROIC without leases is extreme. Equity has been negative since its
buybacks, and Nestle's $7B up-front royalty payment (deferred revenue) funds assets. The lease-adjusted ROIC
(12-33% since FY2015) is the comparable figure.

## Market behaviour

`show --market` and the `api` functions below describe how the stock has traded. They forecast nothing: there are
no trading signals, chart patterns or oscillators (finstock stores closing prices only). Returns use adjusted
closes, so they include dividends; the benchmark is SPY. Every function takes `as_of`.

- `get_price_history`: daily series for charts: total-return index and SPY's, relative strength, 50- and 200-day
  averages, drawdown from the peak, 60-day volatility, 1-year beta.
- `get_market_summary`: 1-12 month returns, momentum (12 months, skipping the last), the 12-month return over SPY
  and over each other company, trend, distance from the 52-week high, volatility, 5-year beta (monthly returns),
  drawdowns.
- `get_valuation_bands(ticker, "pe")`: a quarterly multiple against the 10-90% range of its own previous 10 years.
  Only earlier quarters count, so there is no hindsight; loss quarters have no P/E and are left out. The band uses
  quarter-end prices: McDonald's P/E of 18 at Q3 2026 (below every earlier quarter) came at $231, and the stock has
  since recovered to $284.
- `get_events` and `get_event_reactions`: results releases, a new year's first outlook, guidance raised or cut
  (one event a day, though the release and the call both state it), and long-term targets, each
  with the return over SPY from the close before the event day to the close of the day after, then over the next
  20 trading days. Most guidance changes come out with the results, so their reaction is the same move
  (`with_results`). Starbucks' 2022 Investor Day (13 September), 2023 Reinvention Update (2 November, with
  the Q4 results) and 2026 Investor Day (29 January) are dated from the documents themselves (below).

The typical reaction to results (the median move over SPY, either way) is about 2% for McDonald's, 3% for Starbucks
and 6% for Chipotle.

## What the price implies

`show --implied` and `api.get_implied` run a reverse DCF: the free cash flow growth that today's enterprise value
implies, in both lease views. Valuation models are plugins (`finstock/valuation`, `@register_model`); each gets
the same point-in-time bundle (`api.get_valuation_inputs(ticker, as_of=...)`) and returns implied figures, its
assumptions and its checks. `api.list_valuation_models()` lists them.

- **Point in time:** the bundle holds what was filed and traded by the day: the latest 10-K, the latest quarterly
  balance sheet (debt, cash, and lease liabilities where the 10-Q gives them, Starbucks; McDonald's and Chipotle
  report them in the 10-K only), the four quarters up to it, the cover share count, and the price, 10-year yield
  and 5-year beta of that day. The forecast starts after that quarter, so cash already in the balance sheet is
  not counted again as future cash flow.
- **Cash flow:** operating cash flow - capex - share-based pay. The lease view adds back the after-tax interest
  part of rent and counts lease liabilities as debt, as `show --quality` does. The base is the revenue of those
  four quarters at the average FCF margin of the last 3 fiscal years (`base="last"`: their FCF as reported). A
  year without a lease schedule takes the nearest year's lease interest, so both views average the same years.
- **Discount rate:** WACC at market weights. Cost of equity = 10-year Treasury + beta x 5% (`erp=`); beta from 5
  years of monthly returns against SPY, adjusted towards 1 (0.67 x measured + 0.33). Cost of debt = interest over
  average debt, between the 10-year yield and 5 points above it; for lease debt the lease discount rate. Tax: the
  median effective rate of 5 years (tax over net income + tax where an early filing tags no pretax income).
- **Growth path:** the solved rate for 5 years, a straight-line fade to the terminal rate by year 10, then the
  terminal rate for ever: 2.5% (`terminal=`), at most the 10-year yield. Solved by bisection between -50% and
  +100% a year.
- **Implied figures:** growth for years 1-5, FCF in year 10, the revenue growth that needs at the median FCF
  margin of 5 years, the unit count it needs (scaled by systemwide sales where the company gives them, as
  McDonald's does, since a franchisor's revenue is mostly rent and royalties; sales per unit growing at the
  terminal rate), and the terminal value's share.
- **Checks** (`flags`): the model reproduces the market value, the solution is unique, the discount rate exceeds
  terminal growth, the base cash flow is positive, years with negative cash flow, a terminal value above 85% of the
  total, lease debt estimated from the payment schedule (before ASC 842, discounted at the cost of debt when no
  lease rate had been reported yet), and inputs filled in (share-based pay, tax rate, lease interest).
- **Sensitivity:** `api.get_implied_sensitivity(view=...)` gives the implied growth for risk premiums of 4-6% and
  terminal growth of 1.5-3.5%; `show --implied` prints both views.
- **History:** `api.get_implied_history` repeats the solve on each 10-K filing day since FY2010, with what was
  known that day, and sets it against what followed: `realized_growth_5y`, the growth of the same base cash flow
  over the next 5 years from today's figures (`realized_years`: fewer where not reported yet, at least 3).

On 11 December 2026 (rent view / lease view, cash flow to the latest quarter): McDonald's price implies 8.7% /
7.8% FCF growth for 5 years (WACC 7.1%), Starbucks 21% / 20% from its depressed FY2024-2026 margin, Chipotle 17% /
15%. Against what followed (rent view): Chipotle's prices of February 2021-2023 implied 33-42% and it delivered
32-37%; in 2014-2016 they implied 5-21% and it shrank. Starbucks' prices of November 2021-2023 implied 15-21% and
it delivered -8% to +6%; those of 2012-2014 implied 12-25% and it delivered 21-53%. McDonald's 2011-2016 prices
imply slightly negative growth: with a 10-year yield near 2% and a beta of about 0.4 its WACC was 4.4-6.2%, and even
a 6% premium gives no growth (2015). Its cash flow then changed by -3% to +2% a year, close to that; after the
2017-2021 filings it grew 9-13% a year against 3-7% implied. The sensitivity grid shows how much such years depend
on the premium.

## Starbucks (SBUX)

Starbucks runs with the same coverage as McDonald's: statements and checks, business segments, release KPIs,
guidance, notes and schedules, document text, market data and valuation.

```bash
uv run finstock crawl SBUX --source all   # 10-K/10-Q, 8-K exhibits, IR event pages, Wayback copies
uv run finstock extract SBUX && uv run finstock validate SBUX
uv run finstock show SBUX --quarterly --kpis    # comparable sales, transactions, ticket; stores by segment and type
uv run finstock show SBUX --guidance            # targets since fiscal 2005 against what was reported
```

What is different from McDonald's, and how finstock handles it:

- **Fiscal year.** 52 or 53 weeks, ending on the Sunday nearest 30 September (`fiscal_year_end_month = 9`). Q1 FY2026
  ends on 28 December 2025. Document names on the IR site ("Q1 FY26", "1Q23", "SBUXQ22023") are read as fiscal
  quarters (`IrSite.fiscal_year_end_month`). The ASC 842 lease figures start in FY2020, the first fiscal year that
  began after 15 December 2018.
- **Stock split.** 2-for-1 on 9 April 2015 (`splits`). Share counts, per-share amounts and EPS guidance filed before
  it are restated per today's share and noted in `facts.csv`. The SEC cross-check accepts a value that differs from
  SEC's by exactly the split ratio. Valuation divides prices and dividends as traded by every later split, using
  Tiingo's split factor.
- **IR site.** investor.starbucks.com allows crawling with a `Crawl-delay` of 10 seconds, which the fetcher honours
  per host. Its listings are drawn by JavaScript, so the crawl starts from the sitemap (`IrSite.sitemap_urls`,
  `sitemap_pattern`): event pages carry transcripts, "Earnings at a Glance" sheets and release PDFs. `wayback` adds
  older copies of the same document folder.
- **Operating income.** It includes income from equity investees (Starbucks' share of joint ventures such as Korea
  and, from FY2026, the China joint venture with Boyu), so the identity check adds it. Two items sit outside total
  costs: the $91.3M gain on the Seattle's Best Coffee sale (FY2023) and a $30.2M property gain in 2011Q4.
- **Known differences.** `CompanyPlugin.known_differences` maps a check name and period to the reason someone found.
  Such a check shows as a warning with "(known: ...)" in place of a failure: the two gains above, segment
  totals restated later (FY2012-2013), partly tagged segments during the FY2012 reorganisation, and the Q4 FY2020
  dividend that was declared in Q1 FY2021.
- **Coverage.** `validate` lists every fiscal period since FY2007 without a company comparable sales figure, store
  count or net openings, and every fiscal year without guidance. Its first run found FY2010 Q1-Q3 (the figures sit in
  the highlight list and name no market), now read. Four gaps remain, all in the documents (`known_gaps`): FY2008 Q2
  and Q3 (the releases give only a "mid-single-digit decline" and a "slight deterioration" in U.S. comparable
  sales) and FY2008 Q4 (U.S. -8% and International flat, no total). Fiscal 2022 guidance, which the Q4 FY2021
  release defers to the call, now comes from the call. For McDonald's the same check found 2007-2008 missing; it is
  now clean from 2007.

Release KPIs (`kpis.csv`):

- **Comparable sales**, with the change in transactions and average ticket, by segment (U.S., North America, Americas,
  China/Asia Pacific, China, EMEA, International, global). Quarters FY2004-FY2026, fiscal years where the release
  gives them. From FY2010 they come from tables: the segment results and supplemental data (one table per segment)
  and, in 2011-2018, a summary table. Before FY2010, and for the global figure from FY2019, they come from sentences
  ("comparable store sales growth of eight percent for the quarter", "Global comparable store sales increased 4%").
  Sentences about targets, a single month or a single week are left out. A figure in a quarter's highlight list
  that names no market ("Comparable store sales increased 4%" under "Fiscal First Quarter 2010 Highlights") is the
  company total. FY2008 Q2-Q4 have no company figure (see the coverage check below).
- **Store data**: units (stores) open at the period end (`units`, `units_company_operated`, `units_licensed`) and
  net units opened (and transferred) in the quarter and year to date (`units_net_opened`, ...), by segment,
  ("coffeehouses" from FY2026), FY2004-FY2026. The checks:
  segments add up to the total, company-operated plus licensed equals all stores, net openings in a year equal the
  change in the year-end count, and the four quarters add up to the year. All pass.
- **Employees** from Item 1 of the 10-K, FY2002-FY2026: worldwide, U.S. and outside the U.S.

Guidance comes from the "Fiscal 20XX Targets" (later "Guidance") section of each release: revenue growth,
comparable sales (global and by market), net new stores, GAAP EPS, tax rate, capex and operating margin, 224
statements for FY2005-FY2027. Figures in words ("three percent to seven percent", "mid single digits", "double
digits", "mid-teens") and the low or high end of a range are read as ranges. Non-GAAP figures, quarter targets and
the explanation after a target ("..., reflecting 15% to 20% growth over non-GAAP EPS") are left out.

The investor-day news releases add 17 multi-year targets (`guidance.targets`, `investor_update` documents). They state
them in sentences, not in a table as McDonald's does: "From fiscal 2023 to fiscal 2025, Starbucks expects comparable
store sales growth to be in the range of 7% to 9% annually, both globally and in the U.S." gives a row per year and
market; "approach 45,000 stores by the end of 2025" and "approximately 55,000 stores by 2030" are store count
targets; "set guidance for FY24. Global comps between 5-7 percent, ..." gives the next year's guidance. Non-GAAP
EPS growth, targets for a single market's store growth and the slide decks (labels and figures, no sentences) are
left out. The 2022 roadmap gave the fiscal 2025 targets; Starbucks withdrew its guidance for that year in October
2024. Of the targets with a result so far, FY2023 was met (comparable sales 8%, revenue growth 11.6%, store growth
6.5% against roughly 7%), FY2024 and FY2025 were missed.

From fiscal 2016 Starbucks often states or revises its guidance on the earnings call only: the fiscal 2022
outlook, and in fiscal 2024 the January and April cuts ("we are revising our full year fiscal year 2024 guidance to:
Global revenue growth of low-single digits from our previous range of 7% to 10%; Global and US comps of low-single
digit decline to flat, ..."). `guidance.calls` reads the prepared remarks of each call transcript (not the Q&A): a
statement counts if its sentence names the fiscal year, or follows one about that year's guidance, and uses a
forward verb ("expect", "guidance", "revising"). Left out: the earlier figure a revision mentions, quarters, the
long-term growth model, results already reported, a single market's figure unless the market is named as the
item ("China comp"), non-GAAP figures (unless GAAP is given alongside), figures "excluding" an effect, and
sentences about past years only. Years named up to three ahead are targets ("operating margins between 13.5% and
15% ... by fiscal 2028" at the 2026 Investor Day); an investor-day transcript's statements are marked as targets.
This adds 62 statements from 2016-2026, including a new item, `eps_growth` (diluted EPS growth). "Decline to flat"
and "single-digit decline" ranges are read with their sign.

Current SBUX result: 500 documents (145 10-K/10-Q, 135 8-K exhibits, 90 from the IR site, 130 Wayback copies),
460 with searchable text. The "Spotlight Series: Partner Promise" transcript (fall 2024), once a copy cut off at
1 MB, is whole since a recrawl but scanned, with no text layer. 70 filings with XBRL give FY2007-FY2026 statements and 2008Q3-2026Q4 quarters, plus 511
segment facts. `validate`: 2,448 ok, 127 warnings (4 of them known coverage gaps), 0 failed. Most warnings are real year-on-year swings of more
than 50% (the FY2013 Kraft arbitration charge, the pandemic, the FY2018 Nestlé up-front payment).

## Chipotle (CMG)

Chipotle runs with the same coverage: statements and checks, release KPIs, guidance and long-term targets, notes,
document text, market data and valuation. It reports one segment, so there are no business-segment facts.

```bash
uv run finstock crawl CMG --source all   # 10-K/10-Q, 8-K exhibits, archived IR documents (see below)
uv run finstock extract CMG && uv run finstock validate CMG
uv run finstock show CMG --quarterly --kpis   # comparable sales, restaurants, openings, AUV
uv run finstock show CMG --guidance           # outlook since 2007 against what was reported
```

What is different, and how finstock handles it:

- **Sources.** The SEC (`edgar`, `edgar-8k`) and the Wayback Machine (`wayback`). The releases, outlooks and 10-K
  text are all in the 8-K exhibits and filings, from 2005. ir.chipotle.com itself is not crawled: its `robots.txt`
  disallows its PDFs (`Disallow: *.pdf`), and its listings are drawn by JavaScript. The archived copies of its
  documents are taken from the Wayback Machine (a decision made in December 2026; `companies/cmg/documents.py`).
  They are 14 annual reports with the shareholder letter (FY2005-FY2017 except FY2012, FY2024, FY2025) and two
  non-GAAP reconciliations (Q3 2016, Q1 2025), for `finstock search`. The site's 2016-2018 files are named by a code
  (`/static-files/<uuid>`), so every archived PDF there is downloaded and named from its first page. Three reports
  (FY2005, FY2009, FY2013) are pictures without text: their year comes from the PDF's creation date, and search
  cannot read them. The copies of SEC filings, charters and codes stored there (43) are kept as `other`, so later
  crawls skip them. The 2017 letter's PDF uses a font the text reader cannot decode, so search finds it only in
  part.
- **Statements.** Chipotle's first XBRL 10-K is FY2010 (with 2008-2010), so the income and cash-flow statements run
  FY2008-FY2025 and the balance sheets FY2009-FY2025; quarters 2009Q2-2026Q3. Until 2017 its only revenue,
  food and beverage sales, is tagged `us-gaap:FoodAndBeverageRevenue` with no total (`mapping.toml`); FY2014-2015
  tag the cash-flow totals as continuing operations (now in `concepts.toml` for every company).
- **Stock split.** 50-for-1 on 26 June 2024 (`splits`).
- **8-K corrections** (`edgar_8k_corrections`). The Q1 2016 results release is exhibit 99, not 99.1, and the Q2 2016
  results 8-K (21 July 2016) is tagged item 9.01 only, so a search for results filings missed it. Both are now
  read as results, which completes 2016 for the event reactions and the KPIs.
- **8-K periods.** Chipotle sometimes gives the quarter end itself as the event date of a results 8-K (2015-2018).
  The period rule now takes the last quarter end on or before the event date. A recrawl corrects the kind and period
  of documents already archived without downloading them again (`crawl` prints how many).
- **Rent.** `rent_expense` is the fixed rent: minimum rentals to FY2018, operating lease cost for FY2019. Later
  10-Ks tag only the total lease cost, so `lease_cost_total` carries the whole series: minimum plus contingent
  rentals to FY2018, then `LeaseCost` (fixed, variable and short-term lease cost), $0.10B (FY2009) to $0.67B
  (FY2025).
- **Known differences.** The deferred tax table has a "Valuation allowance" line that federal + state + foreign
  leave out (7 years). SEC's company facts keep the FY2020 10-K's sign error for FY2018 income tax. The 2006 releases
  (before the coverage period) differ by two closures from the change in the restaurant count.

Release KPIs (`kpis.csv`), 779 values from 84 releases (2005Q2-2026Q3) and the 10-Ks:

- **Restaurant data table** at the end of every release, five quarters: restaurants opened, closures and relocations
  (one outflow), restaurants at the period end, average restaurant sales (trailing 12 months), comparable restaurant
  sales. Its row labels and date headers changed over the years ("Dec. 312007", month and day over the year); a dash
  is zero, and a table without a closures row (2013) had none. The fourth-quarter release gives the year's openings
  and closures as the sum of its quarters.
- **Partner-operated (licensed) restaurants** abroad, from 2024 Q2: from their own table (2024 Q4, from 2026) or the
  text ("one international licensed restaurant"). `units` and `units_opened` are company-owned plus partner-operated
  (all company-owned before 2024 Q2). The checks: company-owned plus partner-operated equals all restaurants and all
  openings, openings less closures equal the change in the company-owned count, and the four quarters add up to the
  year. All pass from 2007.
- **From the text**: the year's comparable sales (FY2005-FY2025), comparable transactions and average check (from
  2018), read in the year's or the quarter's part of the highlights by their headings.
- **Employees** from Item 1 of the 10-K, FY2006-FY2025.

Guidance comes from the "Outlook" section of each release: comparable restaurant sales, new restaurant openings
(company-owned only in 2024 Q3-2025, by region for 2027) and the tax rate, 248 statements for FY2007-FY2027. An
outlook stated against an earlier range ("at or above the high end of the previously announced range of 190-205",
"at the lower end of ... 130 to 150") reads as an open or one-point range; quarter outlooks are left out. The tax
rate target is the "underlying" rate before discrete items (from 2019), so the reported rate falls below it in most
years since. In 2020 the releases withdrew the outlook (COVID-19, `known_gaps`). Openings were within the latest
range in every year but 2018 (137 against "the lower end" of 130-150).

Chipotle has held no investor day filed with the SEC; its long-term targets are in the results releases. The
fourth-quarter 2021 release raised the North American goal from 6,000 to "at least 7,000" restaurants and set unit
growth of 8% to 10% a year. The unit growth target is read for the five years after (`guidance.targets`): met in
2023-2025, 7.4% in 2022. The 7,000 restaurants and AUVs "beyond $4 million" (2024-2025) never name a year, so they
have nothing to be checked against and are not rows.

Current CMG result: 273 documents (90 10-Q, 30 10-K, 94 8-K exhibits, 14 annual reports, 2 non-GAAP sheets,
43 other website files), 237 with searchable text. 66 filings with
XBRL give 3,109 facts. `validate`: 1,363 ok, 76 warnings (12 of them known differences), 0 failed. The other 64 are
real year-on-year swings of more than 50%: the 2016 food-safety collapse and recovery, the 2019 lease accounting
change, the 2020 tax benefit. Coverage is clean from 2007: comparable sales, restaurants, openings, average
restaurant sales and employees in every period, guidance in every year but 2020.

## Adding a company

1. `finstock/companies/<ticker>/plugin.py`: subclass `CompanyPlugin` and decorate it with `@register`. Set the
   ticker, name, `sec_cik` (for SEC filers) and an `IrSite` (start pages, link rules).
2. `mapping.toml`: company-specific tags (`<prefix>:...`) and overrides of `concepts.toml`.
3. Import it in `registry._load_builtin`.
4. Run `crawl`, `extract` and `validate`, then fix the mapping until validation is clean.
5. Release KPIs and guidance: `extract_kpis` / `extract_guidance` return rows from `parse.kpis.kpi_row` and
   `parse.guidance.guidance_row`. Readers of numbers and dates in words are in `parse/words.py`.
6. A reader for the investor-day targets (multi-year and store count goals), as for McDonald's and Starbucks; for a
   company without an investor day, the long-term targets in its releases (Chipotle).
7. `coverage`, from fiscal 2007 (earlier statements are out of scope): comparable sales and units every quarter,
   guidance every year. Read the documents behind each gap `validate` lists and fix the reader; list a gap only when
   the company published no figure (`known_gaps`, with the reason).
8. Investor-site documents (decks, annual reports, transcripts). Crawl the site itself (`--source ir`) where it
   lets crawlers in. Where it does not, crawl the Wayback Machine's copies (`--source wayback`) and leave `ir` out of
   `sources()`. That covers bot protection that refuses automated clients (McDonald's), a `robots.txt` that disallows
   the documents (Chipotle) and listings drawn by JavaScript. Files named by a code get their kind and period from
   their content (`classify_download`, as in `companies/cmg/documents.py`). Record in the plugin which case applies.

Everything company-specific stays in the plugin; the shared modules do not change for a new company:

- `fiscal_year_end_month` (and the same on `IrSite`), `splits` for stock splits since the first XBRL filing,
  `IrSite.sitemap_urls` for IR sites whose listings need JavaScript.
- `unit_name`: what the company calls its units. Store and restaurant counts use the same KPI keys for every
  company (`units`, `units_opened`, `units_closed`, `units_net_opened`, `units_company_operated`, `units_franchised`,
  `units_licensed`), so they compare across companies; the labels say "Units (restaurants)" or "Units (stores)".
- `kpi_rules` (`finstock.rules`): the relations `validate` checks, e.g. `PartsAddUp("units", ("units_franchised",
  "units_company_operated"))`, `SegmentsAddUp("units")`, `CountChange("units", ("units_opened",), ("units_closed",))`.
  `result_checks` does the same for segment results read from release tables; `extra_checks` takes checks no rule
  expresses (McDonald's systemwide sales cross-check).
- `guidance_labels`, `guidance_ranges` and `guidance_actuals`: the company's own guidance items, next to the common
  ones (capex, tax rate, margins, revenue growth, EPS, comparable sales, unit counts) in `parse/guidance.py`.
- `known_differences` for failures you have explained.
- `coverage` (`Coverage`, `GuidanceCoverage`) and `known_gaps`: the core KPIs every report should give, and the
  periods where the documents have none, with the reason. `validate` warns for every other period without one.

`extract` compares every table it writes with the one it replaces and prints what changed (`--changes` lists each
value). After a change to a shared parser, rerun `extract` for every company: a regression shows there, since the
data itself is not in the repository.

Non-US companies: EU issuers publish ESEF annual reports as inline XBRL, so `parse/ixbrl.py` applies unchanged.
Only the source (`ir` or a filings.xbrl.org adapter) and an IFRS concept mapping are new.

## Development

```bash
uv run pytest              # offline: synthetic XBRL and release documents built in the tests
uv run ruff check . && uv run ruff format --check .
```

## Integration into emfin (later)

- Move `finstock/` into the emfin workspace (`[tool.uv.workspace] members`), so `finapi` depends on `finstock`.
- Replace `store.py` with a `findb` repository. Add `finapi refresh-stocks` next to `refresh-datasets`, a
  `routers/stock.py` with stable `detail.code` errors, and a German finpage route (e.g. `/aktienanalyse`).
