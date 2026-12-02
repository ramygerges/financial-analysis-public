# Financial Analysis

A personal tool for ingesting company financial statements from the
[Financial Modeling Prep](https://financialmodelingprep.com) API into MySQL, then
screening and analysing them.

FastAPI + SQLAlchemy Core on the back end, server-rendered Jinja2 with htmx,
Alpine.js and Tailwind on the front. No build step beyond a Tailwind CSS
compile; no JavaScript bundler.

## Pages

| Page | What it does |
| --- | --- |
| **Dashboard** | Navigation plus a live database connection check. |
| **Execute Commands** | Fetch every statement FMP has for one ticker and store what's missing, with live progress. |
| **Populate Companies** | Run FMP's stock screener and ingest all newly-discovered tickers concurrently. |
| **Delete Statements** | Remove stored statements for a ticker/period, optionally within a fiscal-date range. |
| **Consolidated Analysis** | ~50 computed metrics per fiscal date for one company, in two views: **Financials** - the income statement, balance sheet and cash flow lines, a section each, and the returns on capital (ROCE, FCFROCE) - and **Valuation** - the limit prices and market caps, multiples and per-share figures. Hide any row with the eye beside its name; hidden rows - FCF Yield, ROE and ROA to begin with - wait under **Hidden rows** at the bottom of the table, a tick away from coming back. An optional currency multiplier, and a CSV export of the view on show, less its hidden rows. Each year's three limit prices say how far the price was below or above them - *20% undervalued* - the latest year's against today's price, shown and changeable above the table - in the limit prices' own currency, or switched to the one the stock trades in - and each earlier year's against the stock's close on that year end. Quarterly figures are annualized wherever they multiply one period's cash flow or operating income - a quarter's × 4, a half year's × 2, told by how far each report is from the one before, since many Hong Kong companies report halves - so the limit prices and limit market caps are a year's, EV/OI and MCAP/FCF multiples of a year's, and ROCE and FCFROCE a year's return on the capital employed on that date, and the limit prices are measured the same way, the latest against today's price and each earlier one against its own period-end close. Enterprise value is the investor's own, **Ramy Enterprise Value** - market cap less net cash, net cash being cash & short-term investments less short- and long-term debt - shown beside FMP's. EV/OI is measured on it, and the EV limit price is the price at which it would be seven times a year's operating income: seven times that, plus net cash, over diluted shares - the EV/OI limit market cap being the same before the division. Rest the pointer on a limit price for a moment and its workings open: the formula's own figures, one step a line, down to the figure in the cell - and the price it was measured against, brought into the limit price's currency, down to the percentage under it. Drag the rows into the order you want; it is saved and kept. **Update** fetches whatever that ticker and period are missing, from the source the company was added with (FMP, DART for a Korean filer, MOPS for a Taiwanese one), and refreshes the table in place. |
| **Compare Fundamentals** | Two companies' Consolidated Analysis figures side by side, each over fiscal dates of its own - Apple's 2011 to 2016 beside Lever Style's 2021 to 2025 - annual or quarterly. Up to four metrics, as a table of figures per company and a chart per metric of how far each grew from the start of its window - or, for a margin, return or multiple, of the ratio itself; hover a chart for the figure and date behind each point. |
| **Company Screener** | ~20 filters over each company's latest fiscal period, with CSV export - its industry among them, found by typing a few of its letters. Sortable, and paginated with links to the first, last and nearby pages and a box to jump to any page. Each ticker opens that company's annual Consolidated Analysis. Market caps are in US dollars, so a company reporting in yen and one reporting in dollars sort and filter on one scale. Drag a column's header to move it, or hide it with the eye under its name - hidden columns wait under **Hidden columns** below the results, a tick away from coming back. |
| **View Metrics** | Per-company trend charts, a DCF valuation, and raw statement tables - annual or quarterly, one at a time, switched beside the tabs. Both of the valuation's values per share are compared with today's price, which sits with its other assumptions and can be changed like them - in the values' own currency, or switched to the one the stock trades in. |
| **Analyses** | One analysis per business you investigate, each worked through the same framework: six sections to start with - Business Economics, Management, Products/Services, Competitive Advantages, Business Model, Growth Runway - each a page of headings with questions beneath them, an answer box for every question and, behind *Show prompt*, the prompt you would give an AI model for it - or have Claude answer a question, a heading or a whole section straight into the boxes, from your own figures first and the company's filings for the rest (see *Answering with Claude*). Pick a company (or type the name of one you have not stored) to start its analysis, a copy of the framework template whose answers save as you type, and show formatted once you click away - an answer pasted with ChatGPT's copy button is Markdown, and its tables, bold and lists read as they did there. Click a formatted answer to change it. The list underneath opens each one, and says how many of its questions are flagged to monitor: flag one whose answer is worth coming back to and it is listed under **To Monitor** on the analysis's own page - a link straight to it, with the start of its answer and since when it has been watched. Every analysis ends at a **verdict**, set at the top of that page: red flags, doesn't pass, or a good business - which gets a thesis, explained like you are five and in full, and the price worth paying, against which the latest close says *At your price* or how far above it the market still is. The template and every analysis are edited in place the same way. |
| **My Portfolio** | Positions you own, built from individual purchase lots and priced from the last daily close. Shows price gain and total return (price plus dividends received), in the local currency and USD, and whether each position and lot is held short- or long-term. |
| **Transactions** | Every buy and sell in the order it happened, with the position left after each. The one place a recorded trade can be corrected. |
| **Dividends** | Every dividend your holdings have paid you, per ticker: each payment's ex-date, amount per share, the shares you held and what it came to, in the local currency and USD - plus totals for all time, the last 12 months and each year. |
| **vs S&P 500** | What the portfolio returned since a date - your first purchase by default - against what the index returned over the same days, as two percentages and a chart. A table of your positions shows each one against the index on its own; tick the ones to compare together, or pick **Only** on a row to compare just that one. |
| **Compare Stocks** | Up to five tickers side by side over the same window - year to date, 1, 2 or 5 years, or a custom range - as one chart with every line starting from 0%, and each ticker's percentage change listed beside it, best first. |

### Short and long term

My Portfolio's **Term** column says whether what you hold has been held more
than a year - the line between a short- and a long-term gain when you sell.
Each lot is **Short** or **Long**. A position is **Long** when every lot it
still holds is, **Short** when none is, and **Partial Long** when it is some of
each. Two things about it are deliberate:

- **The anniversary is still short-term.** The holding period starts the day
  after the purchase and has to pass a year, so a lot bought on 5 February 2024
  is Short on 5 February 2025 and Long on the 6th - the worked example in IRS
  Publication 550. Years are calendar years, not 365 days.
- **Only what you still hold counts.** A lot you have sold out of is not being
  held at all, so it cannot make a position bought this year Partial Long. What
  is left of a part-sold lot keeps its purchase date.

Hovering a Term gives the date the next lot turns long-term. Sorting by the
column ranks positions by how much of each is long-term.

### Transcribed filings

Some companies no source here can read. SHEIN (0625.HK) listed in Hong Kong on
1 September 2026, so its history is in a prospectus: FMP has its profile and no
statements, Yahoo has part of it, and the HKEXnews reader only reads annual and
interim reports. Its statements are typed in from the filings instead, into
`data/filings/0625.HK.json`, and ingested like any other source:

```bash
python -m app.cli populate-ticker 0625.HK --period annual --source filings
```

The file holds the lines the filings print, in their own units, with the pages
each period came from; the subtotals FMP itemises and the financial metrics are
worked out from them. `tests/test_filings_client.py` reconciles every statement
in every file - each against its own totals, and each period's opening cash
against the last one's close - so a mistyped figure fails a test rather than
reaching the database. The source is offered only for a ticker that has a file.

What SHEIN has published: audited years 2023 to 2025, and Q1 and Q2 of 2025 and
2026. Q2 is printed as a quarter for the income statement only; its cash flow is
the half year less Q1. There is no balance sheet at 31 March or 30 June 2025,
and no quarter of 2023 or 2024, nor Q3 or Q4 2025. Its convertible preferred
shares are a liability in those statements until they converted at listing,
which is why equity is a deficit and current liabilities jump in 2025.

### Taiwanese listings (MOPS)

FMP doesn't carry every Taiwanese company - it has nothing for QNAP (7805.TWO).
For TWSE (`.TW`) and TPEx (`.TWO`) tickers there are two more sources: **MOPS**
(公開資訊觀測站), the exchange's own filing system and Taiwan's DART, and Yahoo.
MOPS needs no key:

```bash
python -m app.cli populate-ticker 7805.TWO --period quarter --source mops
```

It reads each quarterly report's XBRL, back to 2013. Where a period has no
report of its own, the next year's report carries it as a comparative - QNAP
went public in late 2024, so its FY2022, Q1 2024 and Q3 2024 exist only that
way. Quarters are worked out the way Taiwan reports them: the income statement's
own quarter where the report prints one, the year to date less the last report's
otherwise (the cash flow is only ever year to date), and Q4 as the year less
nine months. A quarter that can't be isolated is left out rather than stored as
a half year. Depreciation is itemised in the cash flow, so EBITDA is filled;
shares are the period-end count, share capital over the par value; prices and
the English name come from Yahoo.

MOPS is slow - it throttles each connection to about 20KB/s, and a report is
around 650KB - so the first ingest of a company takes a few minutes. Every
report is cached under `.cache/mops/`, and an Update after that only fetches
what is new. `MOPS_CONCURRENCY` (default 4) sets how many download at once; MOPS
blocks clients that ask too fast. Banks and insurers file on a different
taxonomy and aren't mapped.

### Korean listings (DART): interest and dividends

A Korean filer's income statement prints **finance costs** and **finance
income** (금융비용, 금융수익), not interest: they hold exchange losses and gains
too. JVM's FY2025 finance costs of ₩3.00B were ₩0.95B of interest and ₩2.05B of
translation losses. So interest expense and interest income are read from each
annual report's finance note, the same document the depreciation note comes
from, and on the consolidated basis. A quarter's note covers the year to date,
so quarterly interest is left blank, as quarterly depreciation is. Consolidated
Analysis shows a blank interest expense as 0, and its interest cover as N/A.

**Dividends paid** are every dividend line on the cash flow statement added
together, matched by code or by label. JVM files the line with no standard code
before FY2024, and as an interim dividend (중간배당) in FY2016.

Statements already stored keep what they were stored with until fetched again
with `--replace`:

```bash
python -m app.cli populate-ticker 054950.KQ --period annual --source dart --replace
```

### Comparing against the S&P 500

The **vs S&P 500** page answers "have I beaten the market since I started", and
two things about it are deliberate, because the obvious version of each is
wrong in a way that still produces a believable number.

**The portfolio's return is time-weighted.** `value_now / value_then - 1` is
the right formula for a basket bought once and never touched, and a portfolio
is not that: buying more shares raises today's value without the holdings
having performed. Measured that way a portfolio that did nothing but receive a
deposit beats the index. So each day's return is measured against the capital
actually at work that day and the days are chained together - which is what
makes the result comparable to an index, because an index *is* a time-weighted
return with no deposits to remove. The card under the chart shows the money
that went in and out, and says in as many words that the change in value is not
the return.

**Dividends are counted on both sides or neither.** `^GSPC` - what everyone
means by "the S&P 500" - is a price index and excludes dividends. Comparing it
against a portfolio return that includes them hands the portfolio the index's
yield, roughly two points a year, for free. The **Measure** control therefore
moves both sides at once: *total return* counts your dividends and benchmarks
against `^SP500TR`, *price only* drops them and benchmarks against `^GSPC`.

A holding Yahoo will not serve a price history for is left out of the
percentages **and** out of the cash flows, and named on the page - keeping its
purchases while losing its prices would report a portfolio that pays for shares
it never receives.

Price histories are fetched once and cached in-process for six hours, so
changing the date recomputes without touching the network. The page renders
first and loads the comparison into itself, because a cold cache is a dozen
Yahoo requests.

### Comparing some of your positions

The table under the controls lists every position you have held, sold-out
ones included. All of them are ticked to begin with, which is the whole
portfolio. Untick some and the figures, the chart and the card underneath
cover only the ones left, measured as a portfolio of their own - the same
time-weighted arithmetic over fewer lots. **Only**, at the end of a row,
compares that position by itself; **Compare all**, or the box in the header,
brings the rest back. The address bar keeps the choice, so a reload or a
bookmark returns to it, and a link like `/portfolio/benchmark?tickers=AAPL`
opens on one position.

Each row also shows that position alone - its return, the index's and the
difference - whatever is ticked. Two rules keep those figures honest:

- **Each position is measured over its own days.** A row starts from the later
  of the start date and the position's first purchase, and the index's figure
  on that row is over the same days, so it differs from row to row. The same
  goes for what is ticked: *Since inception* starts from the first purchase of
  those positions, not of the whole portfolio. An earlier date you pick
  yourself is brought forward to it, and the page says so.
- **A position sold out ends on its last sale.** Measured on to today, the index
  would keep compounding through months the money was no longer in it. So a
  sold-out position's row, and a comparison of positions that had all been
  sold, stop on the day the last share went - and the page says that too.
  Selling out and buying back later is not an end: the days in between count
  as cash earning nothing, as they always have.

### Arranging the Consolidated Analysis rows

Drag a row by any part of it - its name, a figure, the gap between - and drop
it where you want it; the other rows step aside to show where it will land.
Near the top or bottom of the table, dragging scrolls it. A click that does not
move is still a click, so selecting two cells to compare them works as before.
The grip beside each name drags too, and with it focused the up and down arrow
keys move the row; on a touch screen the grip is what drags, so a finger on
the rest of the row still scrolls.

Rows move within their own list: Valuation's, or one of Financials' three
sections. The order is the same for every company and period, saved as soon as
a row is dropped and shown from then on. The reset icon beside the export, shown
once a view's rows have been moved, puts that view back and leaves the other as
it is. The CSV export keeps the standard column order, so a spreadsheet built
on it is not upset by a drag. A metric added to the code later turns up beside
the one it follows by default, and an order saved before the table had views
still orders each section.
`migrations/009_add_consolidated_row_order.sql` adds the table the order lives
in - run it with `financial-analysis migrate`.

A hidden row keeps its place in its section, so showing it again puts it back
where it was. Which rows are hidden is the same for every company, and only
the changes from the default are saved (`migrations/013_add_consolidated_row_visibility.sql`),
so a row the code starts hiding later is hidden for you too unless you have
shown it.

### The screener's market caps, columns and industries

**Industry** finds an industry from whatever is typed, out of every one a
stored company is filed under, each with how many are. Best matches first: a
name that starts with it (`soft`), then one whose words start with the words
typed, in any order (`agri inp`, `reg bank`), then one it appears in (`ware`).
Only when none of those match does it try the letters in order, for
abbreviations and slips (`sw app`, `sofware`); the letters that matched are
bold. The arrows and Enter pick one, the cross clears it back to Any, and
leaving the box with a half-typed word puts back what was picked - the search
only ever filters on an industry as stored.

**Market cap (USD)** is each company's market cap in US dollars, and it is that
figure the market cap sort and the market cap range go by. A stored market cap
is in the currency the company reports in, and is the one on its fiscal date -
that day's close times the shares - so it is converted at that currency's rate
on that same day, the last on or before it. Today's rate would put a year-old
market cap into today's dollars, which is neither what it was then nor what it
is now. Hover a figure for what it was converted from, and at what rate.

- **The rates are Yahoo's**, through the six-hour cache Compare Stocks fills:
  one request per currency serves every fiscal date in it, so only the first
  search after a restart waits on them. A currency Yahoo has no rate for leaves
  its companies without a dollar market cap: shown as N/A, sorted last, and
  outside any market cap range.
- **Only the market cap is converted.** Revenue and operating income are still
  in the reporting currency, which the **Reported in** column - hidden to begin
  with - shows. The deep-value screens (market cap below cash, net cash - cash &
  short-term investments less short- and long-term debt - or working capital;
  operating income above market cap) compare the market cap with the company's
  own figures, so they keep to the reporting currency, where the two agree.
- The CSV export carries both: `market_cap` as reported, `usd_rate`, and
  `market_cap_usd`.

The columns can be arranged as on Consolidated Analysis. Drag a header - by
any of it, the sort link included, or by the grip under its name, whose left
and right arrow keys move it too - and drop it where you want it; a click that
does not move still sorts. The eye under a header hides the column: it waits
under **Hidden columns**, below the results, a table of the hidden columns'
figures beside each ticker, with a box on each to tick it back. Ticker stays
first, and stays. The order and the hidden columns are the same for every
search, saved as soon as they change, and **Reset columns** puts them back.
`migrations/014_add_screener_columns.sql` adds the two tables they live in -
run it with `financial-analysis migrate`.

### Comparing values with the market's price

Consolidated Analysis' three limit prices - *Limit Price FCF DAxCapex*, *OI MCAP*
and *OI EV* - and View Metrics' two DCF values per share are each shown with how
far the market's price is below or above them. These rules decide the number:

- **It is measured against the value**: (value - price) / value. A limit price of
  100 makes a price of 80 *20% undervalued* and a price of 120 *20% overvalued*.
  It is the discount to intrinsic value that value investors quote, so the cheap
  side never passes 100%. A value of zero or less gets no percentage: a negative
  limit price is no price at all.
- **Each year meets the price of its own time.** The latest year's limit prices,
  and the DCF, are measured against today's price. Each earlier year's are
  measured against what the stock closed at on that year's fiscal year end -
  the last close on or before it, within ten days - because those figures were
  what the market had to go on then, and today's price would credit them with
  everything that came after. Hover a percentage for the close behind it. Yahoo's
  closes are adjusted for later splits, and so are the share counts the
  providers report for past years, so the two meet on the same footing. A year
  the stock did not trade near - before it listed, or before Yahoo's prices
  begin in 2010 - has no percentage.
- **Currencies are converted before anything is compared.** A value is in the
  currency the company reports in and the price in the one it trades in - Pop
  Mart reports in CNY and trades in HKD; a London stock is quoted in pence. The
  price is brought into each value's currency at Yahoo's rate on the price's own
  day - today's for today's price, the year end's for a year-end close - and
  the line beside the price says what today's came to. Each limit price is in
  its own statement's currency: the FCF one is built from the cash flow
  statement, the other two from operating income.
- **The currency multiplier leaves them alone.** They are ratios of a value to a
  price, so it would cancel out - they are worked out from the reported figures,
  at full precision rather than the table's two decimals.
- **Annual figures only.** The limit prices multiply a year's cash flow or
  operating income, and a quarter's is a fraction of that, so the quarterly view
  shows none.

Today's price is Yahoo's latest - during trading hours, the current price - and
the year-end closes come from the same daily history, from the six-hour cache
Compare Stocks uses, fetched after the page has rendered so the table never
waits on it. Today's price fills the price box, where you can type your own
instead: the latest year's percentages recompute as you type, and *use it* puts
Yahoo's back. A price you type lasts until you leave the page. Beside the box on
Consolidated Analysis is the market cap at its price, in the currency the box
shows - the price times the latest period's diluted share count, the one the
limit prices divide by, so it meets the Limit Market Cap rows the way the price
meets the limit prices. A London price in pence makes a market cap in pounds.

On both pages the box shows its price **in the currency the values are in** -
the limit prices', or the DCF's: Lever Style's in USD, though it trades in HKD -
with a switch to the currency the stock trades in; the line beside the box, or
on View Metrics under the values, gives it in the other. The DCF's currency is
that of the latest annual cash flow statement, whose free cash flow it values,
whichever period the statement tabs show. A price can be typed in either,
whichever the box is showing, and switching carries it across at today's rate.
Converted prices are rounded the way prices are shown - to the cent, or four
significant figures under one - and switching back restores what was typed
rather than a figure converted there and back.

### Comparing stocks

**Compare Stocks** takes any symbol Yahoo prices - a stock, an ETF, an index
like `^GSPC` - not only companies you have ingested; the ticker box suggests
those, but does not restrict to them. Each figure is one division, the last
close over the first, so the rules are about *which* two closes:

- **A price change, in the ticker's own currency.** Yahoo's closes are adjusted
  for splits but not for dividends, so a stock that pays out its earnings is
  understated against one that keeps them. Every ticker is measured the same
  way, which is what makes the lines comparable with each other.
- **Measured from the last close on or before the start date.** Year to date
  runs from the previous year's final session, as it does everywhere else.
- **A ticker listed after the start is measured from its first close**, and
  flagged, rather than left out or drawn flat for months it did not trade. If
  none of them reach back that far, the window opens on the earliest price.
  Histories here begin in 2010.

The address bar carries the tickers and the window, so a reload, a bookmark or
the back button returns to the same comparison. Histories share the six-hour
cache described above.

### Comparing fundamentals

**Compare Fundamentals** sets two companies against each other by how they
grew rather than by size, so the windows need not overlap or be the same
length - and the same company can sit on both sides, to set its recent years
against its early ones. The figures are Consolidated Analysis' own, worked out
by the same formulas; a test holds every metric on offer to the table's row of
the same name. The rules:

- **An amount's growth is measured from the first figure in the window**:
  each figure over that one, less one, in the company's own reporting
  currency. No currency is converted - a ratio of two figures in the same
  currency needs none.
- **Only from a figure above zero.** A company that starts at a loss, or at
  nothing, has no growth to measure from: the arithmetic would call a loss
  shrinking from 10 to 5 a fall of 50%. It gets no line, and the chart says
  why; its figures are still in the table. After the first figure anything
  goes - a profit turning into a loss is a fall of more than 100%.
- **Capex and dividends grow as the payment does.** They are reported as
  negative numbers, so they need a first figure below zero, and -10 to -20 is
  +100%.
- **A metric missing from the first date** is measured from its first figure,
  and the chart says so.
- **The x-axis is time since each window opened** - years, or quarters -
  worked out from the days between rather than by counting columns, so a year
  missing from the middle of a history leaves a gap instead of moving
  everything after it a year early.
- **Margins, returns and multiples are drawn as themselves.** They are ratios
  already, and "ROCE grew 40%" from 10% to 14% reads as something it is not.
  So a ratio's line is the ratio, on an axis of percent or of times, and under
  each figure is how far it is from the first in points (+4.0 pts) or in the
  multiple's own units (+5.00 on a PE). A ratio needs no first figure above
  zero: a negative margin is drawn. The two growth rates are left out - each is
  measured from the row before, which a window's first date does not have.

Every change to the controls recomputes, and the address bar carries the
comparison - both companies, their dates, the period and the metrics - so a
reload or a bookmark comes back to it. A date one company does not have in the
period on show - after a switch from annual to quarterly - falls back to its
earliest or latest, as its select then says.

### The analysis framework

The framework is stored in the database, in three tables - `framework_sections`,
`framework_headings` and `framework_questions` - and is edited where it is
read:

- **On the Analysis Framework page**, click a section's name or description to
  edit it. Clicking anywhere else on its tile opens the section. The grip in a
  tile's corner moves the section: drag the tile to any place in the grid -
  the others step aside to show where it will land - or, with the grip
  focused, move it with the arrow keys, left and right one place and up and
  down a row. The new order is saved as soon as it changes, and the sections'
  pages lead on to each other in it. **Add section**, the last place in the
  grid, adds one after the others: name it and press Enter, and its tile is
  there to describe or open. The remove button in a tile's other corner
  removes the section with its headings and questions - and on an analysis,
  their answers - after asking for a second click.
- **On a section's page**, click a heading or a question to edit it; add
  questions under a heading, or a new heading at the bottom; remove either with
  the remove button beside it, which asks for a second click first. Removing a
  heading removes its questions. The arrows beside a heading move it up or down;
  a question moves within its heading by dragging the grip to its left (or, with
  the grip focused, the up and down arrow keys). A new order is saved as soon as
  it changes.

Enter or clicking away saves, and Escape puts the old text back. A name or
question emptied and left is put back rather than saved.

`migrations/006_add_analysis_framework.sql` creates the tables **and fills them
with the starting framework**, so run it once with `financial-analysis migrate`.
After that the database is the only copy: editing the migration changes nothing
on a database that has already had it.

Every question gets the same answer box, which starts one line tall and grows
with what is typed, so a figure like `$2M` and a few paragraphs both fit. On the
template the boxes only show what an analysis will look like, and nothing typed
into them is saved.

Every question can also carry a **prompt**: the question put the way you would
ask an AI model, to paste into one along with the company's figures - "calculate
the average and median ROCE over the last 5 years, with and without cash" where
the question only says "return on capital employed". It stays out of the way
until asked for. *Show prompt* under the question reveals it, with a button that
copies it, and *Enter prompt* stands in its place until one is written. Write it
in the box that opens and click the check - or press Ctrl/⌘+Enter - to save it;
Enter starts a new line, and Escape puts back what was there. Click a prompt that
is showing to change it, and empty it to remove it. A box left open is saved as
it stands if you leave the page, unless it has been emptied: a prompt is only
ever removed with the check. Unlike the answer boxes, the template's prompts are
saved - they are what a new analysis starts with.

### Business analyses

**Analyze a business**, on the Analyses tab, starts an analysis of one company:
pick it from the suggestions (companies you have stored, by ticker or name), or
- if it is not there - type its name and choose *Analyze by name*. There is one
analysis per ticker, and one per name for a company without one; asking for a
company that already has an analysis opens it instead.

A new analysis is a **copy** of the template as it stands at that moment,
prompts included, and from then on the two are independent: reshape an
analysis - rename, add, remove or reorder anything, its sections included, or
tailor a prompt to the company, exactly as on the template - and the template
and every other analysis are untouched; change the template, and analyses
already started keep what they had. So a prompt written on the template reaches
the analyses started after it, not those already under way. Answers save as you
type, a moment after you stop, and a corner indicator says when they have (or
have not).

Removing an analysis, with the button at the end of its row in the list, takes
its copy of the framework and every answer in it - the button asks for a second
click first, and the template and the other analyses are untouched. The company
can be analysed again afterwards, from the template as it stands then.

The copies live in the framework's own tables: a section with an `analysis_id`
belongs to that analysis, one without belongs to the template.
`migrations/007_add_business_analyses.sql` adds the `analyses` table, that
column and the questions' `answer`, and `migrations/008_add_question_prompts.sql`
their `prompt` - run them with `financial-analysis migrate`.

### Answering with Claude

Instead of copying a prompt into an AI model and its answer back, Claude can
write the answers into the boxes itself:

- **Answer with Claude**, beside the title of an analysis's section page,
  answers every question in the section that has no answer yet.
- **The sparkles on a heading** answer just that heading's empty questions.
- **The sparkles on a question** answer that one question. If it already has
  an answer, the button asks for a second click before replacing it.

Claude is given **your own figures first**: the Financials view of
Consolidated Analysis for the company, the last ten years and four interim
periods, with how your own metrics (Ramy FCF, capital employed, net cash) are
worked out. It is told to take every figure from those and to read the
company's filings - with Anthropic's web search and fetch tools - only for
figures you don't have, and for what figures can't answer: who runs the
business, its customers, its competitors. A company analysed by name alone, or
with no statements stored, is answered from its filings. Claude links the
sources it read in each answer.

A section or heading is **one request**, not one per question: Claude reads an
annual report once for every question that needs it, and its reply is split
back into the boxes. Each answer shows as it is written, and is saved the
moment it is finished, so leaving the page loses nothing - come back and the
answers are there, or still arriving. A card in the corner says what Claude is
doing (searching, reading a report, writing answer 3 of 9), and once it is done,
how many tokens it read and wrote and how many searches and pages it took,
which is most of what it cost. **Stop** ends a run: the answers it finished are
kept, the one it was writing is not.

**Nothing you have written is overwritten.** A section or heading only asks
about empty questions, and an answer you type into a box while Claude is
working on it is kept, with a note saying Claude's was dropped. A question
Claude could not answer says why under its box.

It needs an Anthropic API key - from console.anthropic.com - in `.env` as
`ANTHROPIC_API_KEY`. The API is billed per use, separately from any Claude or
ChatGPT subscription. Without a key the buttons say so, and everything else
works as before. It answers with Claude Opus 5.5 at high effort;
`CLAUDE_ANSWERS_MODEL` and `CLAUDE_ANSWERS_EFFORT` (`low`, `medium`, `high`,
`xhigh` or `max`) in `.env` change that - lower effort is cheaper and quicker.

### The Claude Desktop connector

The same answering, from the Claude app on your Claude plan instead of
through the API and its separate bill. The connector (`app/mcp_server.py`) is
an MCP server that lets Claude Desktop see your analyses and write into their
answer boxes. In a chat, ask for what you want answered:

> Answer the empty questions in JVMCO's Red Flags section.

Claude finds the analysis and section, reads the unanswered questions with
their prompts and your figures for the company, researches what the figures
don't cover, and saves each answer as it goes. It follows the same rules as the
buttons:

- your figures first, and the filings only for what they don't have;
- only empty questions are answered;
- an answer you have written is replaced only if you ask for that.

Refresh the analysis's page to see the answers. For Claude to read filings,
web search has to be on in the chat. Its three tools:

| Tool | What it does |
| --- | --- |
| `list_analyses` | Every analysis, and each section with how many of its questions are answered. |
| `get_section` | A section's unanswered questions, with their prompts, your figures and how to answer. |
| `save_answer` | One answer into its box. Refuses to overwrite an answer unless told to replace it. |

To add it to Claude Desktop, put this in
`~/Library/Application Support/Claude/claude_desktop_config.json` (Settings ›
Developer › Edit Config) and restart Claude:

```json
{
  "mcpServers": {
    "financial-analysis": {
      "command": "/path/to/financial-analysis/.venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "env": {"PYTHONPATH": "/path/to/financial-analysis"}
    }
  }
}
```

It reads the database named in the project's `.env`, the same one the app
uses. `PYTHONPATH` says which copy of the code runs, which matters when the
project is installed in editable mode from another checkout.

### The verdict

Every analysis ends at one of three outcomes, set in the **Verdict** card at
the top of its page:

| Outcome | What it means |
| --- | --- |
| **Red flags** | Something makes the business too risky to own. |
| **Doesn't pass** | It fails the other parameters. |
| **Good business** | It is worth owning, and worth a thesis. |

A rejection asks why - the flags, or what it failed - and a good business gets
the case for owning it: the **ELI5 thesis** - the case as you would explain it
to a five-year-old, which is what the Analyses list shows under the company -
and the **thesis** in full. Both are written in the same box an answer is, so a
case pasted from an AI model keeps its tables, bold and lists, and both save as
you type. The ELI5 thesis is meant to be short, but keeping it short is yours
to do: it can run as long as the thesis can.

**The price worth paying** is the last of it, and what tells the two halves of
a thesis apart: a business already at a price to invest in, or one to wait on.
Type what you would buy below - in the currency the stock trades in, which the
box names - and the line under it says where the market is: *At your price*, or
*Waiting - 23% above it*, against the latest close. It is never stored, because
it moves with every close; Yahoo is asked for the close when the page opens.

Nothing written is thrown away when the verdict changes. A business rejected
after a thesis was written keeps the thesis, out of sight; one picked up again
still has the flags that put it down. An analysis decided too early goes back
to undecided with **Clear**.

The list on the Analyses tab badges each verdict, shows the start of the ELI5
thesis under the company, and lets a rejected analysis read back: how far
through its questions it got stopped mattering the moment it was put down, so
its progress goes with the emphasis. `migrations/011_add_analysis_verdict.sql`
adds the columns, and `migrations/012_add_analysis_eli5_thesis.sql` turns the
thesis in one line it started with into the ELI5 thesis, keeping what was
written - run them with `financial-analysis migrate`.

## Run the demo

A copy of the app anyone can run, with its own database full of made-up data,
in [Docker](https://www.docker.com/products/docker-desktop/). Nothing else is
needed: no Python, Node, MySQL or API key.

```bash
docker compose up --build
```

Then open <http://localhost:8080>. The first start takes a few minutes, while
the image builds and MySQL sets itself up; later ones take seconds.

What it holds:

- **37 fictional companies**, from 2015 to the latest quarter, in five
  currencies, made by `app/demo_data.py`. Their books are kept a quarter at a
  time, so the balance sheets balance and cash carries from one period to the
  next, and their prices are made from their statements. Seven tell a story
  a page here is built to find: Cobalt Cloud Systems grows from losses to a
  26% margin, Kaizen Precision trades below its net cash, Jade Bay Textiles
  reports half years, Silverline Medical's customers keep paying later.
- **A made-up portfolio of real stocks**, bought on real dates at that day's
  close, priced live from Yahoo - so My Portfolio, Dividends, vs S&P 500 and
  Compare Stocks need an internet connection.
- **Five analyses** of the fictional companies, one at each verdict.

Every page says it is a demo. Change anything: it is that person's own copy,
kept between restarts. `docker compose down -v` stops it and deletes its
database, so the next start begins afresh. Set `DEMO_PORT` to serve on another
port. A Financial Modeling Prep key in `demo.env` turns on fetching real
companies too.

To hand it to someone without giving them the repository:

```bash
scripts/package_demo.sh
```

writes `financial-analysis-demo.zip` from the last commit, so nothing that is
not committed - `.env` least of all - can be in it.

### At a public URL

The same image can be left open to anyone, for a link on a CV, with two more
settings beside `DEMO_MODE=true`:

| Setting | What it does |
| --- | --- |
| `PUBLIC_DEMO=true` | Makes the demo safe to share (below). Refused without `DEMO_MODE`. |
| `DEMO_RESET_HOURS=24` | Puts the database back as the seed left it every that many hours, from inside the app, so no scheduler is needed. Leave it unset for no resets. |

What `PUBLIC_DEMO` changes (`app/public_demo.py`):

- **Nothing costs money or quota, or reaches a provider on a visitor's
  behalf.** Execute Commands, Populate Companies and Delete Statements show
  what they do instead of their forms, and their requests, Consolidated
  Analysis' Update and Answer with Claude are refused with a sentence saying
  why. Set no API keys at all.
- **Real stocks are priced from a frozen Yahoo snapshot,**
  `app/demo_prices.json.gz`, never from Yahoo itself, so the demo works from
  cloud servers Yahoo turns away and every visitor sees the same returns. The
  banner gives the day it was taken. To move it forward, or after adding a
  stock to the demo's portfolio, run `.venv/bin/python
  scripts/record_demo_prices.py` with `PUBLIC_DEMO` off and commit the file.
  A page asking for a symbol it lacks logs "Not in the public demo's price
  snapshot".
- **Visitors share one database,** so writes are limited to 300 every ten
  minutes from one address, request bodies to 256 KB, and the banner says
  changes are shared and when they are undone.
- **There is a tour,** at `/start` ("Start here" in the sidebar), linking to a
  page that shows each feature. Link to it rather than to the dashboard.
- FastAPI's `/docs`, `/redoc` and `/openapi.json` are not found.

`python -m app.cli demo-reset` resets it by hand. It refuses unless
`DEMO_MODE` is on and every stored company is one of the demo's made-up ones,
so it can't empty a database of real data.

The container listens on `$PORT` when the platform sets one (8000 otherwise)
and trusts the platform's `X-Forwarded-For` for visitors' addresses; set
`FORWARDED_ALLOW_IPS` to the platform's proxy addresses to trust only those.
It needs a MySQL 8 database (`DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`,
`DB_NAME`); on its first start it creates the tables and seeds them.

### On Railway

Railway builds the `Dockerfile` it finds at the root. A project needs two
services:

1. **MySQL**, from Railway's database templates.
2. **The app**, from this repository (or `railway up` from a checkout), with
   these variables. The `${{MySQL.…}}` ones are Railway references, filled in
   from the MySQL service over the private network:

   ```
   DEMO_MODE=true
   PUBLIC_DEMO=true
   DEMO_RESET_HOURS=24
   DB_HOST=${{MySQL.MYSQLHOST}}
   DB_PORT=${{MySQL.MYSQLPORT}}
   DB_USER=${{MySQL.MYSQLUSER}}
   DB_PASSWORD=${{MySQL.MYSQLPASSWORD}}
   DB_NAME=${{MySQL.MYSQLDATABASE}}
   ```

   Under the app's Settings, set the healthcheck path to `/start` with a
   timeout of 300 seconds, so a deployment counts as up only after the
   migrations and the seed. Then generate a domain under Networking, and link
   to `https://<domain>/start`.

Connected to this repository's `main` branch, Railway redeploys on every
push to it, and the seed leaves an existing demo database as it is.

Keep the app to one replica: the write limit and the reset schedule live in
the process, so two would each keep their own.

### Visit alerts

The app can send a notification to your phone when someone new opens it,
through [ntfy](https://ntfy.sh), a free push-notification app that needs no
account (`app/visit_alerts.py`):

```
Opened /start · came from linkedin.com
Chrome on Mac
81.2.69.142 · Comcast Cable Communications, LLC
San Jose, California, US (approximate)
```

| Setting | What it does |
| --- | --- |
| `VISIT_ALERTS_NTFY_TOPIC` | Turns alerts on, sent to this ntfy topic. Anyone who knows it can read them, so make it long and random. Subscribe to it in the ntfy app. |
| `VISIT_ALERTS_ME_KEY` | Opening `/visit-alerts/me?key=<this>` once in a browser leaves that browser out of alerts for 400 days. Do it on each of your devices. |
| `VISIT_ALERTS_IGNORE_IPS` | Addresses never alerted on, comma-separated: IPs or CIDR ranges. |
| `VISIT_ALERTS_NTFY_SERVER` | Another ntfy server than `https://ntfy.sh`. |

Only a browser loading a page counts. Search engines, link previews, scripts,
a page's own requests, pages that aren't found and Railway's health checks
don't, and one address is alerted on at most once every six hours. The
network and place come from ipinfo.io's free lookup, so each new visitor's
address goes to ipinfo.io as well as to ntfy. An alert whose lookup fails is
sent without them.

## Setup

Requires Python 3.10+, Node (for the Tailwind build) and a MySQL database with
the expected schema already in place.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
npm install
npm run build:css
```

Copy `.env.sample` to `.env` and fill it in:

```
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=your_user
DB_PASSWORD=your_password
DB_NAME=financial_analysis
FINANCIAL_MODELING_PREP_API_KEY=your_key
APP_PORT=8000
# Optional: for Answer with Claude on the Analyses pages
ANTHROPIC_API_KEY=your_key
```

Run it:

```bash
.venv/bin/uvicorn app.main:app --reload --port 8000
```

While editing templates, keep Tailwind rebuilding in another terminal:

```bash
npm run watch:css
```

## Command line

The same ingestion and screening code, without the web UI:

```bash
python -m app.cli populate-ticker AAPL --period annual
```

```bash
python -m app.cli populate-companies --country US --limit 25
```

```bash
python -m app.cli screen --roce-min 15 --pe-max 20 --limit 20
```

`screen` sorts by, and filters on, the market cap in US dollars, as the page does,
and `--industry "Software - Application"` keeps to one industry.

## The database schema is fixed

The five statement tables (`companies`, `income_statements`, `balance_sheets`,
`cash_flow_statements`, `financial_metrics`) already exist and are **never**
created or altered by this application. The two portfolio tables
(`portfolio_holdings`, `portfolio_quotes`) are newer, but the rule is the same:
they are created by running a migration yourself, not by the app.

- `app/db/tables.py` *describes* the schema so queries can be built against it.
  It is never passed to `create_all()` or any other DDL from a request. The one
  piece of DDL the application issues is the migration ledger, created by
  `financial-analysis migrate` - a command you type, never a page you load.
- `tests/schema.sql` is the only table-creating SQL in the repo, and it only
  ever runs against the disposable test database described below.
- `tests/test_schema_drift.py` fails if those two descriptions ever diverge.

### Migrations

`migrations/` holds **one file**, `001_initial_schema.sql`: the entire schema,
including the `schema_migrations` ledger itself. The incremental migrations that
came before it were squashed into it - their effects are all folded in, but the
step-by-step history is gone, which is the trade a squash always makes.

Two properties make it safe to point at a database that already exists:

- **Every statement is `CREATE TABLE IF NOT EXISTS`**, so it creates what is
  missing and leaves the rest alone.
- **It records itself.** The last statement writes its own ledger row, so
  `mysql -u "$DB_USER" -p "$DB_NAME" < migrations/001_initial_schema.sql` leaves
  a correctly-recorded database with no further step. That row's checksum is
  NULL - a file cannot contain its own hash - and `migrate-status` shows it as
  `[self-recorded; checksum not verified]`. Applying it through the CLI instead
  fills the real checksum in.

The one thing it **cannot** do: MySQL has no `ADD COLUMN IF NOT EXISTS`, so it
can create a missing table but not a missing column on a table that already
exists. `financial-analysis migrate` re-checks the schema after applying and
fails loudly, naming the column, if anything is still missing.

A `schema_migrations` ledger records what this database has had, and two CLI
commands manage it:

```bash
financial-analysis migrate-status
```

Read-only. Reports every migration as one of:

| State | Meaning |
| --- | --- |
| `applied` | Recorded in the ledger. Nothing to do. |
| `PENDING` | Not applied. `migrate` will run it. |
| `unrecorded` | Already applied, but not recorded - the normal state of a database that predates the ledger. Needs `--baseline`. |
| `UNKNOWN` | Not recorded, and it has no probe, so the schema cannot be asked whether it ran. |

```bash
financial-analysis migrate            # apply what is pending
financial-analysis migrate --baseline # record what is already applied, without running it
financial-analysis migrate --dry-run  # either of the above, but change nothing
```

**On a database that predates the ledger, run `migrate-status` first.** Its
ledger is empty, so a migration that has already been applied looks unapplied. To
tell the two cases apart, each migration carries a *probe*: a read-only question
to the live schema that answers "has this already been applied?". The initial
schema's probe checks every declared table **and column**, so a database that is
merely close does not get quietly marked complete.

- Reported `unrecorded` (schema already complete): `financial-analysis migrate --baseline`.
- Reported `PENDING` (something is genuinely missing): `financial-analysis migrate`.

`migrate` refuses to run while unrecorded migrations exist, and points you at
`--baseline`, rather than failing partway down the list.

After a squash, rows naming a file that no longer exists are listed by
`migrate-status` as orphans. Nothing reads them; deleting them is optional.

Adding a migration later means adding its probe in `app/db/migrations.py`;
`tests/test_migrations.py` fails if one is missing, and separately fails if
`001_initial_schema.sql` drifts from `app/db/tables.py` or `tests/schema.sql`.

Migrations are **not** atomic, and cannot be: MySQL commits DDL implicitly, so a
file whose second statement fails leaves the first applied. The ledger row is
written only on full success, so a partial failure stays outstanding rather than
being wrongly marked done.

The schema is now written down in three places - `app/db/tables.py` (to build
queries against), `tests/schema.sql` (to create the test database) and
`migrations/001_initial_schema.sql` (to create a real one). `test_schema_drift.py`
and `test_migrations.py` between them fail if any of the three disagree.

### Knowing when a database is behind

`app/db/schema_check.py` compares the live database against `app/db/tables.py`
on every dashboard load and once at startup. A missing table or column, or an
outstanding migration, is named on the dashboard's status card and in the
startup log, with the command that fixes it. It is read-only and never raises -
it reports what to run, it never runs it.

Before this existed the only symptom of a behind database was a 500 mid-request
on whichever page first touched the missing column.

## Testing

Tests never touch a real database. They use a throwaway local MySQL instance
with its own data directory, its own port (**3307**, not MySQL's default) and
its own database name — and `tests/conftest.py` hard-fails if pointed anywhere
else, because the fixtures truncate tables between tests.

```bash
./scripts/devdb.sh start
./scripts/devdb.sh reset-schema financial_analysis_test
python -m pytest
```

All FMP calls are mocked with `respx`, so the suite makes no network requests.

### Provider data the public copy leaves out

FMP's and Yahoo's terms don't allow their data to be passed on, so the public
copy of this repository leaves out three files, from every commit:

- `tests/fixtures/fmp_oracle_036540.json` and
  `tests/fixtures/yahoo_lever_style_1346hk.json`: real FMP and Yahoo output
  that `tests/test_derived_metrics.py` and `tests/test_yahoo_client.py` check
  this app's own figures against. Without them those tests skip, saying why.
- `app/demo_prices.json.gz`: the public demo's frozen Yahoo prices. Without it
  the demo's real stocks have no prices while `PUBLIC_DEMO` is on;
  `scripts/record_demo_prices.py` records it again.

`scripts/publish_public_copy.sh` builds the public copy from `main` and pushes
it. Run it again after new commits to bring the copy up to date.

### Verifying against your real data (read-only)

There is an opt-in suite that runs read-only checks against the real database:
it confirms `app/db/tables.py` matches the live schema column for column, and
that the analysis engine and screener reproduce the previous implementation's
output exactly on real companies.

```bash
VERIFY_REAL_DB=1 python -m pytest tests/test_real_data_readonly.py
```

Every query in that file is a `SELECT`.

### Exercising the write flows safely

To click through Execute Commands / Populate Companies / Delete Statements
without writing to your real database, run the app against the throwaway
instance on port 8001:

```bash
./scripts/devdb.sh start && ./scripts/devdb.sh reset-schema financial_analysis_dev
./scripts/run_against_devdb.sh
```

`scripts/seed_dev_db.py` fills it with fictional companies; it refuses to run
against any database other than the throwaway one.

## Layout

```
app/
  config.py              settings, validated at startup
  demo_data.py           the Docker demo's made-up companies and their prices
  models.py              one plain dataclass per table
  db/
    engine.py            pooled engine
    tables.py            schema description (never DDL)
    migrations.py        the migrations/ ledger and runner (CLI only)
    schema_check.py      is the live database up to date? (read-only)
    repositories/        all SQL lives here, including screener.py
  services/
    fmp_client.py        async FMP client: timeouts, retries, bounded concurrency
    fmp_parsing.py       FMP JSON -> models
    ingestion.py         fetch-and-store orchestration
    consolidated_analysis.py   the per-fiscal-date metric engine (pure)
    fundamentals_comparison.py two companies' metrics as growth from their windows' start (pure)
    dcf_valuation.py     perpetuity-growth DCF (pure)
    portfolio.py         lot -> position valuation, total return (pure)
    benchmark.py         time-weighted return vs the S&P 500 (pure)
    stock_comparison.py  several tickers' price change over one window (pure)
    price_gap.py         how far a price is below a value, across currencies (pure)
    market_prices.py     today's price and exchange rates, for price_gap
    usd_rates.py         each reporting currency's dollar rate on a fiscal date, for the screener
    screener_columns.py  the screener's columns, and how a saved arrangement becomes the table
    portfolio_refresh.py daily closes, FX and dividends for the portfolio
    filings_client.py    statements transcribed into data/filings/, as a provider
    jobs.py              in-process job/progress tracking
  routers/               one module per page
  cli.py                 Typer commands
  static_files.py        the /static mount, revalidated on every load
templates/               base, one per page, partials/ for htmx fragments
data/filings/            statements typed in from filings, one JSON file per ticker
docker/                  the demo container's entrypoint (with Dockerfile, docker-compose.yml, demo.env)
tests/
  reference/             verbatim copies of the previous implementation, used
                         only to prove the rewrite produces identical output
```
