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
| **Consolidated Analysis** | ~50 computed metrics per fiscal date for one company, with an optional currency multiplier and CSV export. |
| **Company Screener** | ~20 filters over each company's latest fiscal period, sortable and paginated, with CSV export. |
| **View Metrics** | Per-company trend charts, a DCF valuation, and raw statement tables. |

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

## The database schema is fixed

The five tables (`companies`, `income_statements`, `balance_sheets`,
`cash_flow_statements`, `financial_metrics`) already exist and are **never**
created or altered by this application.

- `app/db/tables.py` *describes* the schema so queries can be built against it.
  It is never passed to `create_all()` or any other DDL, anywhere.
- `tests/schema.sql` is the only table-creating SQL in the repo, and it only
  ever runs against the disposable test database described below.
- `tests/test_schema_drift.py` fails if those two descriptions ever diverge.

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
  models.py              five plain dataclasses, one per table
  db/
    engine.py            pooled engine
    tables.py            schema description (never DDL)
    repositories/        all SQL lives here, including screener.py
  services/
    fmp_client.py        async FMP client: timeouts, retries, bounded concurrency
    fmp_parsing.py       FMP JSON -> models
    ingestion.py         fetch-and-store orchestration
    consolidated_analysis.py   the per-fiscal-date metric engine (pure)
    dcf_valuation.py     perpetuity-growth DCF (pure)
    jobs.py              in-process job/progress tracking
  routers/               one module per page
  cli.py                 Typer commands
templates/               base, one per page, partials/ for htmx fragments
tests/
  reference/             verbatim copies of the previous implementation, used
                         only to prove the rewrite produces identical output
```
