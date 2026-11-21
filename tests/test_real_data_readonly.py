"""
Read-only verification against the user's REAL database.

Opt-in: skipped unless VERIFY_REAL_DB=1, so a plain `pytest` run never touches
anything but the throwaway instance. Every query here is a SELECT - this module
must never contain INSERT/UPDATE/DELETE/DDL.

Two things it proves that synthetic fixtures can't:
1. app/db/tables.py matches the real live schema, column for column.
2. The rewritten consolidated-analysis engine reproduces the original
   implementation's output exactly on real companies, with all their real
   messiness (NULL columns, missing statement types for a fiscal date,
   negative operating income, tiny/huge share counts, non-USD currencies).
"""

import os

import pytest
import sqlalchemy as sa

from app.config import get_settings
from app.db.repositories import (
    balance_sheets,
    cash_flow_statements,
    companies,
    financial_metrics,
    income_statements,
    screener,
)
from app.db.repositories.screener import ScreenerFilters
from app.db.tables import metadata
from app.services.consolidated_analysis import (
    LIMIT_PRICE_COLUMNS,
    _format_decimal,
    _format_large_number,
    build_consolidated_rows,
    bundles_in_range,
)
from tests.reference.legacy_consolidated import calculate_financial_metrics as legacy_calculate
from tests.reference.legacy_screener import filter_companies as legacy_filter

pytestmark = pytest.mark.skipif(
    os.environ.get("VERIFY_REAL_DB") != "1",
    reason="Read-only real-database checks are opt-in: set VERIFY_REAL_DB=1",
)

SAMPLE_COMPANY_LIMIT = int(os.environ.get("VERIFY_REAL_DB_COMPANIES", "150"))


@pytest.fixture(scope="module")
def real_engine():
    settings = get_settings()
    engine = sa.create_engine(settings.database_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def real_conn(real_engine):
    with real_engine.connect() as conn:
        yield conn


def test_declared_schema_matches_the_real_database(real_engine):
    inspector = sa.inspect(real_engine)
    db_tables = set(inspector.get_table_names())

    for table in metadata.tables.values():
        assert table.name in db_tables, f"{table.name} missing from the real database"
        real_columns = {col["name"] for col in inspector.get_columns(table.name)}
        declared_columns = {col.name for col in table.columns}
        assert declared_columns == real_columns, (
            f"{table.name} drift - only declared: {declared_columns - real_columns}, "
            f"only in database: {real_columns - declared_columns}"
        )


def _sample_company_ids(conn, limit: int) -> list[int]:
    """A spread of companies across the id range, not just the first N."""
    rows = conn.execute(
        sa.text(
            "SELECT DISTINCT company_id FROM income_statements "
            "WHERE period = 'annual' ORDER BY company_id"
        )
    ).scalars().all()
    if len(rows) <= limit:
        return list(rows)
    step = len(rows) // limit
    return [rows[i * step] for i in range(limit)]



# The rewritten engine's deliberate changes from the legacy one, each checked
# against the legacy figure it was derived from, to the rounding of the shown
# figures - and taken out of the row-for-row comparison that follows:
# - an interim period's limit prices, limit market caps and returns on capital
#   are a year's, × 4 for a quarter and × 2 for a half, and its EV/OI and
#   MCAP/FCF are of a year's flow, ÷ 4 or ÷ 2;
# - the MC/FCF limit market cap takes the currency multiplier once, where the
#   legacy code applied it twice.
ANNUALIZED_PRICES = (*LIMIT_PRICE_COLUMNS,)
ANNUALIZED_CAPS = ("Limit Market Cap MC/OI", "Limit Market Cap EV/OI", "Limit Market Cap MC/FCF")
OF_A_YEARS_FLOW = ("MCAP/FCF <= 8", "EV/OI <= 7")
ANNUALIZED_RETURNS = ("ROCE", "ROCE (ex cash)", "FCFROCE D&A & capex", "FCFROCE D&A & capex (ex cash)")
_SCALES = {"T": 1e12, "B": 1e9, "M": 1e6, "K": 1e3}
DEPRECIATION_DEPENDENT = {
    "Limit Price FCF DAxCapex",
    "Limit Market Cap MC/FCF",
    "MCAP/FCF <= 8",
    "FCFROCE D&A & capex",
    "FCFROCE D&A & capex (ex cash)",
}


def _large(text: str) -> float:
    """ "1.23B" -> 1.23e9, as _format_large_number wrote it."""
    if text[-1] in _SCALES:
        return float(text[:-1]) * _SCALES[text[-1]]
    return float(text.replace(",", ""))


def _check_deliberate_changes(new: dict, legacy: dict, length, multiplier, where: str) -> None:
    per_year, rate = length.per_year, multiplier or 1.0
    for column in (*ANNUALIZED_PRICES, *ANNUALIZED_CAPS, *OF_A_YEARS_FLOW, *ANNUALIZED_RETURNS):
        if column in RAMY_EV_ROWS:
            continue  # measured on Ramy EV now, and checked against it in _check_ramy_enterprise_value
        twice_multiplied = column == "Limit Market Cap MC/FCF" and rate != 1.0
        if per_year == 1 and not twice_multiplied:
            continue  # unchanged: compared exactly, with the rest of the row
        shown, original = new.pop(column), legacy.pop(column)
        if shown == "N/A" and new["D&A"] == "N/A" and column in DEPRECIATION_DEPENDENT:
            continue  # legacy read a missing D&A as zero; the D&A row itself still differs below
        if original == "N/A" or per_year is None:
            assert shown == "N/A", f"{column} for {where}: {shown} where legacy has {original}"
            continue
        if column in OF_A_YEARS_FLOW:
            expected, tolerance = float(original) / per_year, 0.0051 + 0.005 / per_year
            assert abs(float(shown) - expected) <= tolerance, f"{column} for {where}: {shown} vs {original}"
        elif column in ANNUALIZED_PRICES or column in ANNUALIZED_RETURNS:
            expected, tolerance = float(original.rstrip("%")) * per_year, 0.005 * per_year + 0.0051
            assert abs(float(shown.rstrip("%")) - expected) <= tolerance, f"{column} for {where}: {shown} vs {original}"
        else:
            expected = _large(original) * per_year / (rate if column == "Limit Market Cap MC/FCF" else 1.0)
            assert abs(_large(shown) - expected) <= 0.011 * abs(expected) + per_year + 1, f"{column} for {where}: {shown} vs {original}"


# The rows measured on the investor's own enterprise value since, not FMP's.
RAMY_EV_ROWS = ("Limit Price OI EV", "Limit Market Cap EV/OI", "EV/OI <= 7")


def _check_ramy_enterprise_value(new: dict, legacy: dict, statements: dict, length, multiplier, where: str) -> None:
    """
    Rows the legacy table never had, and the three it measured on FMP's
    enterprise value, checked against the statements and taken out of the
    comparison: short-term debt; market cap - (cash & short-term investments -
    (short-term debt + long-term debt)); EV/OI on that; and the EV limit price
    and limit market cap at seven times a year's operating income plus net cash.
    """
    rate, per_year = multiplier or 1.0, length.per_year
    fm, bs, income = statements.get("financial_metrics"), statements.get("balance_sheet"), statements.get("income_statement")

    shown_debt, shown = new.pop("Short Term Debt"), new.pop("Ramy Enterprise Value")
    # A missing one - or a missing balance sheet - is zero, as the Long Term Debt row has it.
    expected_debt = _format_large_number(float(getattr(bs, "short_term_debt", None) or 0) * rate)
    assert shown_debt == expected_debt, f"Short Term Debt for {where}: {shown_debt} vs {expected_debt}"
    enterprise_value = net_cash = None
    if bs is not None:
        net_cash = (bs.cash_and_short_term_investments or 0) - ((bs.short_term_debt or 0) + (bs.long_term_debt or 0))
    if fm is not None and fm.market_cap and net_cash is not None:
        enterprise_value = float(fm.market_cap - net_cash) * rate
    assert shown == _format_large_number(enterprise_value), f"Ramy Enterprise Value for {where}: {shown} vs {enterprise_value}"

    # Seven times a year's operating income - its net cash a balance, not annualized - over diluted shares.
    shares = income.weighted_average_shs_out_dil if income is not None else None
    raw_income = income.operating_income if income is not None else None
    limit_cap = None
    if raw_income and bs is not None and per_year is not None:
        limit_cap = float(7 * raw_income * per_year + net_cash) * rate
    operating_income = float(raw_income) * rate if raw_income else None
    multiple = enterprise_value / operating_income if enterprise_value and operating_income and per_year is not None else None
    expected = {
        "Limit Price OI EV": _format_decimal(limit_cap / shares if limit_cap is not None and shares else None),
        "Limit Market Cap EV/OI": _format_large_number(limit_cap),
        "EV/OI <= 7": _format_decimal(multiple / per_year if multiple is not None else None),
    }
    for column in RAMY_EV_ROWS:
        legacy.pop(column)
        figure = new.pop(column)
        assert figure == expected[column], f"{column} for {where}: {figure} vs {expected[column]}"


@pytest.mark.parametrize("period", ["annual", "quarter"])
def test_rewritten_engine_matches_legacy_on_real_companies(real_conn, period):
    company_ids = _sample_company_ids(real_conn, SAMPLE_COMPANY_LIMIT)
    assert company_ids, "no companies found in the real database"

    compared_rows = 0
    for company_id in company_ids:
        income = income_statements.fetch_all_for_company_and_period(real_conn, company_id, period)
        balance = balance_sheets.fetch_all_for_company_and_period(real_conn, company_id, period)
        cash_flow = cash_flow_statements.fetch_all_for_company_and_period(real_conn, company_id, period)
        metrics = financial_metrics.fetch_all_for_company_and_period(real_conn, company_id, period)
        if not any([income, balance, cash_flow, metrics]):
            continue

        for multiplier in (None, 1.37):
            new_rows = build_consolidated_rows(income, balance, cash_flow, metrics, conversion_multiplier=multiplier)

            # Rebuild the same per-date bundles for the legacy function.
            by_date: dict = {}
            for statement in income:
                by_date.setdefault(statement.fiscal_date, {}).update(income_statement=statement)
            for statement in balance:
                by_date.setdefault(statement.fiscal_date, {}).update(balance_sheet=statement)
            for statement in cash_flow:
                by_date.setdefault(statement.fiscal_date, {}).update(cash_flow=statement)
            for statement in metrics:
                by_date.setdefault(statement.fiscal_date, {}).update(financial_metrics=statement)

            legacy_rows: list[dict] = []
            for fiscal_date in sorted(by_date):
                legacy_rows.append(legacy_calculate(by_date[fiscal_date], legacy_rows, multiplier))

            lengths = [bundle.length for bundle in bundles_in_range(income, balance, cash_flow, metrics, None, None)]
            for new, legacy, length, fiscal_date in zip(new_rows, legacy_rows, lengths, sorted(by_date)):
                where = f"company_id={company_id} on {new['Fiscal Date']}"
                _check_ramy_enterprise_value(new, legacy, by_date[fiscal_date], length, multiplier, where)
                _check_deliberate_changes(new, legacy, length, multiplier, where)
            assert new_rows == legacy_rows, f"mismatch for company_id={company_id} period={period}"
            compared_rows += len(new_rows)

    assert compared_rows > 0, "no rows were actually compared"
    print(f"\ncompared {compared_rows} real {period} rows across {len(company_ids)} companies")


@pytest.mark.parametrize(
    "filters",
    [
        ScreenerFilters(exclude_seen=False),
        ScreenerFilters(exclude_seen=True),
        ScreenerFilters(exclude_seen=False, pe_ratio_min=5, pe_ratio_max=25),
        ScreenerFilters(exclude_seen=False, roce_min=10),
        ScreenerFilters(exclude_seen=False, market_cap_less_than_cash="true"),
        ScreenerFilters(exclude_seen=False, tangible_book_greater_than_price=True),
        ScreenerFilters(exclude_seen=False, operating_income_greater_than_market_cap=True),
        ScreenerFilters(exclude_seen=False, market_cap_less_than_working_capital=True),
        ScreenerFilters(exclude_seen=False, shares_dropping_cagr_5pct=True),
        ScreenerFilters(exclude_seen=False, net_profit_margin_min=5, fiscal_year_min=2020),
    ],
)
def test_screener_matches_legacy_on_real_data(real_conn, filters):
    """The rewritten query builder must select exactly the same real companies."""
    legacy_kwargs = {
        "exclude_seen": filters.exclude_seen,
        "pe_ratio_min": filters.pe_ratio_min,
        "pe_ratio_max": filters.pe_ratio_max,
        "roce_min": filters.roce_min,
        "net_profit_margin_min": filters.net_profit_margin_min,
        "fiscal_year_min": filters.fiscal_year_min,
        "market_cap_less_than_cash": filters.market_cap_less_than_cash,
        "market_cap_less_than_net_cash": filters.market_cap_less_than_net_cash,
        "tangible_book_greater_than_price": filters.tangible_book_greater_than_price,
        "operating_income_greater_than_market_cap": filters.operating_income_greater_than_market_cap,
        "market_cap_less_than_working_capital": filters.market_cap_less_than_working_capital,
        "shares_dropping_cagr_5pct": filters.shares_dropping_cagr_5pct,
    }
    new_rows = screener.search(real_conn, filters)
    legacy_rows = legacy_filter(real_conn, filters.period, **legacy_kwargs)

    assert {r["ticker"] for r in new_rows} == {r["ticker"] for r in legacy_rows}
    assert len(new_rows) == len(legacy_rows)
    print(f"\n{len(new_rows)} real companies matched identically")


def test_screener_ev_oi_is_on_ramy_enterprise_value_on_real_data(real_conn):
    """
    The screener's EV/OI is the investor's own enterprise value - market cap
    less cash & short-term investments, plus short- and long-term debt - over
    operating income, for every real company it shows.
    """
    rows = screener.search(real_conn, ScreenerFilters(exclude_seen=False))
    bs = metadata.tables["balance_sheets"]
    sheets = {
        (sheet.company_id, sheet.fiscal_date): sheet
        for sheet in real_conn.execute(
            sa.select(
                bs.c.company_id, bs.c.fiscal_date, bs.c.cash_and_short_term_investments, bs.c.short_term_debt, bs.c.long_term_debt
            ).where(bs.c.period == "annual")
        )
    }
    checked = 0
    for row in rows:
        sheet = sheets[(row["company_id"], row["fiscal_date"])]
        if not row["market_cap"]:
            assert (row["ramy_enterprise_value"], row["ev_oi"]) == (None, None), row["ticker"]
            continue
        net_cash = (sheet.cash_and_short_term_investments or 0) - (sheet.short_term_debt or 0) - (sheet.long_term_debt or 0)
        assert int(row["ramy_enterprise_value"]) == row["market_cap"] - net_cash, row["ticker"]
        operating_income = row["operating_income"]
        if operating_income is None or operating_income <= 0:
            assert row["ev_oi"] is None, row["ticker"]
            continue
        # MySQL keeps four decimal places of a quotient.
        assert float(row["ev_oi"]) == pytest.approx((row["market_cap"] - net_cash) / operating_income, abs=1e-4), row["ticker"]
        checked += 1
    assert checked > 0
    print(f"\n{checked} real companies' EV/OI checked against Ramy enterprise value")


def test_net_cash_screen_on_real_data_is_legacys_less_short_term_debt(real_conn):
    """
    The one screen deliberately changed: net cash now takes off short-term
    debt as well as long-term. It selects exactly the legacy screen's
    companies whose market cap is still below their net cash once short-term
    debt is taken off too.
    """
    filters = ScreenerFilters(exclude_seen=False, market_cap_less_than_net_cash="true")
    found = {r["ticker"] for r in screener.search(real_conn, filters)}
    legacy_rows = legacy_filter(real_conn, filters.period, exclude_seen=False, market_cap_less_than_net_cash="true")

    bs = metadata.tables["balance_sheets"]
    expected = set()
    for row in legacy_rows:
        cash, short_term, long_term = real_conn.execute(
            sa.select(bs.c.cash_and_short_term_investments, bs.c.short_term_debt, bs.c.long_term_debt).where(
                bs.c.company_id == row["company_id"], bs.c.fiscal_date == row["fiscal_date"], bs.c.period == filters.period
            )
        ).one()
        if row["market_cap"] < cash - (short_term or 0) - (long_term or 0):
            expected.add(row["ticker"])

    assert found == expected
    print(f"\n{len(found)} of the legacy screen's {len(legacy_rows)} real companies still have net cash above market cap")


def test_repositories_read_real_companies(real_conn):
    all_tickers = companies.fetch_all_tickers(real_conn)
    assert len(all_tickers) > 0
    sample_ticker = sorted(all_tickers)[0]
    company = companies.fetch_from_ticker(real_conn, sample_ticker)
    assert company is not None
    assert company.ticker == sample_ticker
    assert companies.fetch_by_id(real_conn, company.id).ticker == sample_ticker
