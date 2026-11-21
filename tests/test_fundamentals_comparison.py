"""
Compare Fundamentals: the figures, the growth worked out from them, and the
page that sets two companies' windows side by side.

The figures are Consolidated Analysis' own, so the first test holds every
metric on offer to the table's row of the same name - a formula changed in one
place and not the other fails here.
"""

import html
import json
import random
import re
from datetime import date

import httpx
import pytest

import app.db.engine as engine_module
from app.db.repositories import balance_sheets, cash_flow_statements, companies, financial_metrics, income_statements
from app.main import app as fastapi_app
from app.services.consolidated_analysis import StatementBundle, calculate_row
from app.services.fundamentals_comparison import (
    DEFAULT_METRICS,
    MAX_METRICS,
    METRICS,
    METRICS_BY_KEY,
    build_window,
    chart_values,
    measure,
    parse_metrics,
    period_offsets,
)
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_company,
    make_financial_metrics,
    make_income_statement,
)

COMPANY_ID = 1


def full_bundle(day: date, **overrides) -> StatementBundle:
    """All four statements for one date; `overrides` keyed `statement__field`, e.g. income__revenue."""
    fields: dict[str, dict] = {"income": {}, "balance": {}, "cash": {}, "metrics": {}}
    for key, value in overrides.items():
        statement, field = key.split("__")
        fields[statement][field] = value
    return StatementBundle(
        income_statement=make_income_statement(COMPANY_ID, day, **fields["income"]),
        balance_sheet=make_balance_sheet(COMPANY_ID, day, **fields["balance"]),
        cash_flow=make_cash_flow_statement(COMPANY_ID, day, **fields["cash"]),
        financial_metrics=make_financial_metrics(COMPANY_ID, day, **fields["metrics"]),
    )


def revenue_bundles(*revenues, start_year=2011) -> list[StatementBundle]:
    return [full_bundle(date(start_year + i, 12, 31), income__revenue=revenue) for i, revenue in enumerate(revenues)]


# ------------------------------------------------------------- the figures


@pytest.mark.parametrize("seed", range(20))
def test_every_metric_is_the_consolidated_tables_figure(seed):
    """Formatted the table's way, each metric reads exactly as its row does - over randomised statements."""
    rng = random.Random(seed)

    def amount():
        return rng.choice([-1, 1, 1, 1]) * rng.randint(1_000, 900_000_000_000)

    def ratio(low, high):
        """A ratio as the provider stores it - sometimes missing, sometimes zero."""
        return rng.choice([None, 0, rng.uniform(low, high), rng.uniform(low, high)])

    bundle = full_bundle(
        date(2020, 12, 31),
        income__revenue=amount(),
        income__gross_profit=amount(),
        # Zero now and then: several ratios are N/A on a zero.
        income__operating_income=rng.choice([0, amount(), amount()]),
        income__operating_expenses=amount(),
        income__net_income=amount(),
        income__interest_expense=rng.choice([None, amount()]),
        income__weighted_average_shs_out_dil=rng.randint(1_000_000, 20_000_000_000),
        income__gross_profit_ratio=rng.uniform(-1, 1),
        income__operating_income_ratio=ratio(-1, 1),
        cash__operating_cash_flow=rng.choice([0, amount(), amount()]),
        cash__depreciation_and_amortization=rng.choice([None, amount()]),
        cash__capital_expenditure=rng.choice([None, -abs(amount())]),
        cash__dividends_paid=rng.choice([None, -abs(amount())]),
        balance__total_assets=abs(amount()),
        balance__total_current_assets=abs(amount()),
        balance__cash_and_short_term_investments=rng.choice([None, abs(amount())]),
        balance__cash_and_cash_equivalents=rng.choice([None, abs(amount())]),
        balance__total_current_liabilities=rng.choice([0, abs(amount()), abs(amount())]),
        balance__long_term_debt=rng.choice([None, abs(amount())]),
        balance__short_term_debt=rng.choice([None, abs(amount())]),
        balance__total_liabilities=abs(amount()),
        balance__total_equity=rng.choice([None, 0, amount()]),
        balance__retained_earnings=rng.choice([None, amount()]),
        balance__goodwill=rng.choice([None, abs(amount())]),
        balance__wacc=ratio(0, 0.2),
        metrics__market_cap=abs(amount()),
        metrics__enterprise_value=abs(amount()),
        metrics__tangible_book_value_per_share=rng.choice([None, 0, rng.uniform(-50, 50)]),
        metrics__pe_ratio=ratio(-80, 80),
        metrics__return_on_equity=ratio(-1, 1),
        metrics__return_on_tangible_assets=ratio(-1, 1),
        metrics__free_cash_flow_yield=ratio(-0.2, 0.2),
        metrics__debt_to_equity=ratio(0, 5),
        metrics__interest_coverage=ratio(-20, 50),
    )
    row = calculate_row(bundle, [])
    for metric in METRICS:
        expected = row[metric.name]
        # The table leaves Tangible Book Per Share, PE, DE Ratio and Interest
        # Coverage unformatted; compare them as numbers.
        if isinstance(expected, float):
            expected = f"{expected:.2f}"
        assert metric.format(metric.value(bundle)) == expected, metric.name


def test_a_missing_statement_is_no_figure_rather_than_zero():
    """The table shows 0 for goodwill with no balance sheet at all; charted, that would be a collapse."""
    bundle = StatementBundle(income_statement=make_income_statement(COMPANY_ID, date(2020, 12, 31)))
    for key in ("goodwill", "capex", "dividend_paid", "cash_invest", "long_term_debt", "market_cap", "price"):
        assert METRICS_BY_KEY[key].value(bundle) is None, key
    assert METRICS_BY_KEY["revenue"].value(bundle) == 100_000_000


def test_a_figure_the_statement_leaves_empty_is_zero_as_in_the_table():
    bundle = full_bundle(date(2020, 12, 31), balance__goodwill=None)
    assert METRICS_BY_KEY["goodwill"].value(bundle) == 0


def test_the_ratios_have_no_currency_and_the_growth_rates_are_left_out():
    names = {metric.name for metric in METRICS}
    assert "Revenue Growth Rate" not in names and "Oper Inc. growth rate" not in names
    assert {METRICS_BY_KEY[key].ratio for key in ("gross_profit_ratio", "roce", "roce_ex_cash", "fcf_yield")} == {"percent"}
    assert {METRICS_BY_KEY[key].ratio for key in ("ev_oi", "pe", "de_ratio", "interest_coverage")} == {"multiple"}
    assert not any(metric.monetary for metric in METRICS if metric.ratio)
    assert not METRICS_BY_KEY["shares_outstanding"].monetary
    assert all(metric.monetary for metric in METRICS if metric.key != "shares_outstanding" and not metric.ratio)


# ------------------------------------------------------------- growth


def test_growth_is_measured_from_the_first_figure_in_the_window():
    bundles = revenue_bundles(100, 150, 80, 200)
    series = measure(METRICS_BY_KEY["revenue"], bundles, period_offsets([b.income_statement.fiscal_date for b in bundles], "annual"))
    assert [point.change for point in series.points] == pytest.approx([0, 50, -20, 100])
    assert series.base is series.points[0]
    assert series.last.change == 100
    assert not series.starts_late


def test_a_series_starting_at_a_loss_has_no_growth():
    """A loss shrinking from -10 to -5 is not a fall of 50%, and -10 to +5 is not a fall of 150%."""
    bundles = [full_bundle(date(2011 + i, 12, 31), income__net_income=value) for i, value in enumerate((-10, -5, 5))]
    series = measure(METRICS_BY_KEY["net_income"], bundles, [0, 1, 2])
    assert series.unmeasured == "sign"
    assert all(point.change is None for point in series.points)
    assert [point.value for point in series.points] == [-10, -5, 5]


def test_a_series_starting_at_zero_has_no_growth():
    bundles = [full_bundle(date(2011 + i, 12, 31), balance__goodwill=value) for i, value in enumerate((0, 50))]
    assert measure(METRICS_BY_KEY["goodwill"], bundles, [0, 1]).unmeasured == "sign"


def test_after_the_first_figure_a_profit_turning_into_a_loss_falls_more_than_all_of_it():
    bundles = [full_bundle(date(2011 + i, 12, 31), income__net_income=value) for i, value in enumerate((10, -5))]
    assert measure(METRICS_BY_KEY["net_income"], bundles, [0, 1]).points[1].change == -150


def test_a_payment_out_grows_as_the_payment_does():
    """Capex is reported negative: -10 to -20 is twice as much spent, +100%."""
    bundles = [full_bundle(date(2011 + i, 12, 31), cash__capital_expenditure=value) for i, value in enumerate((-10, -20, -5))]
    series = measure(METRICS_BY_KEY["capex"], bundles, [0, 1, 2])
    assert series.unmeasured is None
    assert [point.change for point in series.points] == pytest.approx([0, 100, -50])


def test_a_payment_out_that_starts_at_nothing_has_no_growth():
    bundles = [full_bundle(date(2011 + i, 12, 31), cash__dividends_paid=value) for i, value in enumerate((0, -20))]
    assert measure(METRICS_BY_KEY["dividend_paid"], bundles, [0, 1]).unmeasured == "sign"


def test_a_metric_missing_from_the_first_date_is_measured_from_its_first_figure():
    first = StatementBundle(income_statement=make_income_statement(COMPANY_ID, date(2011, 12, 31)))
    bundles = [first, full_bundle(date(2012, 12, 31), cash__operating_cash_flow=40), full_bundle(date(2013, 12, 31), cash__operating_cash_flow=60)]
    series = measure(METRICS_BY_KEY["operating_cash_flow"], bundles, [0, 1, 2])
    assert series.starts_late
    assert series.base.fiscal_date == date(2012, 12, 31)
    assert [point.change for point in series.points] == [None, 0, 50]


def test_a_ratio_is_measured_in_points_and_drawn_as_itself():
    """A margin from 10% to 14% is 4 points up, not 40% growth."""
    bundles = [full_bundle(date(2011 + i, 12, 31), income__gross_profit_ratio=value) for i, value in enumerate((0.10, 0.14, 0.08))]
    metric = METRICS_BY_KEY["gross_profit_ratio"]
    series = measure(metric, bundles, [0, 1, 2])
    assert series.unmeasured is None
    assert [point.change for point in series.points] == pytest.approx([0, 4, -2])
    assert [point.y(metric) for point in series.points] == pytest.approx([10, 14, 8])
    assert metric.format(series.points[1].value) == "14.00%"
    assert metric.format_change(series.points[1].change) == "+4.0 pts"


def test_a_ratio_that_starts_below_zero_is_still_drawn():
    bundles = [full_bundle(date(2011 + i, 12, 31), income__operating_income_ratio=value) for i, value in enumerate((-0.05, 0.02))]
    series = measure(METRICS_BY_KEY["operating_income_ratio"], bundles, [0, 1])
    assert series.unmeasured is None
    assert series.last.change == pytest.approx(7)


def test_a_multiple_is_drawn_as_itself_and_changes_in_its_own_units():
    # Ramy enterprise values of 700 and 1,000: market cap less 20 of cash, plus 5 and 15 of debt.
    debt = {"balance__cash_and_short_term_investments": 20, "balance__short_term_debt": 5, "balance__long_term_debt": 15}
    bundles = [
        full_bundle(date(2011, 12, 31), metrics__market_cap=700, income__operating_income=100, **debt),
        full_bundle(date(2012, 12, 31), metrics__market_cap=1_000, income__operating_income=100, **debt),
    ]
    metric = METRICS_BY_KEY["ev_oi"]
    window = build_window(bundles, [metric], "annual")
    [series] = window.series
    assert [point.value for point in series.points] == [7, 10]
    assert metric.format_change(series.last.change) == "+3.00"
    assert [slot["y"] for slot in chart_values(series, window.span)] == [7, 10]
    assert chart_values(series, window.span)[1]["value"] == "10.00"


def test_a_metric_with_no_figure_anywhere_says_so():
    bundles = [StatementBundle(income_statement=make_income_statement(COMPANY_ID, date(2011 + i, 12, 31))) for i in range(2)]
    series = measure(METRICS_BY_KEY["capex"], bundles, [0, 1])
    assert series.unmeasured == "empty"
    assert series.base is None and series.last is None


# ------------------------------------------------------------- the axis


def test_offsets_count_years_elapsed_not_columns():
    """A year missing from the middle leaves a gap rather than sliding the rest left."""
    dates = [date(2011, 12, 31), date(2012, 12, 31), date(2014, 12, 31), date(2015, 12, 31)]
    assert period_offsets(dates, "annual") == [0, 1, 3, 4]


def test_offsets_ride_out_52_and_53_week_years():
    """Apple's year ends drift across late September - each is still one year on."""
    dates = [date(2011, 9, 24), date(2012, 9, 29), date(2013, 9, 28), date(2014, 9, 27), date(2015, 9, 26), date(2016, 9, 24)]
    assert period_offsets(dates, "annual") == [0, 1, 2, 3, 4, 5]


def test_quarterly_offsets_count_quarters():
    dates = [date(2024, 3, 31), date(2024, 6, 30), date(2024, 9, 30), date(2024, 12, 31), date(2025, 6, 30)]
    assert period_offsets(dates, "quarter") == [0, 1, 2, 3, 5]


def test_chart_values_fill_every_step_and_keep_the_later_of_two_dates_on_one():
    bundles = [
        full_bundle(date(2011, 12, 31), income__revenue=100),
        full_bundle(date(2012, 3, 31), income__revenue=110),  # a moved year end, rounding to step 0
        full_bundle(date(2013, 12, 31), income__revenue=150),
    ]
    window = build_window(bundles, [METRICS_BY_KEY["revenue"]], "annual")
    assert window.offsets == (0, 0, 2)
    values = chart_values(window.series[0], span=3)
    assert len(values) == 4
    assert values[0]["date"] == "2012-03-31"
    assert values[1] is None and values[3] is None
    assert values[2] == {"y": 50.0, "value": "150", "date": "2013-12-31"}


def test_the_window_reports_its_reporting_currency():
    bundles = [
        StatementBundle(income_statement=make_income_statement(COMPANY_ID, date(2020, 12, 31), currency="CNY")),
        StatementBundle(balance_sheet=make_balance_sheet(COMPANY_ID, date(2021, 12, 31), currency="HKD")),
    ]
    assert build_window(bundles, [], "annual").currency == "HKD"


# ------------------------------------------------------------- choosing metrics


def test_parse_metrics_keeps_known_keys_in_order_once_each_up_to_four():
    chosen = parse_metrics("net_income, nonsense,revenue,net_income,capex,da,goodwill")
    assert [metric.key for metric in chosen] == ["net_income", "revenue", "capex", "da"]
    assert len(parse_metrics(",".join(metric.key for metric in METRICS))) == MAX_METRICS
    assert parse_metrics("") == []


def test_the_defaults_are_known_metrics():
    assert [metric.key for metric in parse_metrics(",".join(DEFAULT_METRICS))] == list(DEFAULT_METRICS)


# ------------------------------------------------------------- the page


@pytest.fixture
def client(conn):
    fastapi_app.dependency_overrides[engine_module.get_connection] = lambda: conn
    transport = httpx.ASGITransport(app=fastapi_app)
    yield httpx.AsyncClient(transport=transport, base_url="http://test")
    fastapi_app.dependency_overrides.clear()


def seed(conn, ticker, years, revenues, period="annual", month=12, day=31):
    company = companies.insert(conn, make_company(ticker=ticker, name=f"{ticker} Holdings"))
    dates = [date(year, month, day) for year in years]
    income_statements.bulk_insert_new(
        conn, [make_income_statement(company.id, d, period, revenue=r) for d, r in zip(dates, revenues)]
    )
    balance_sheets.bulk_insert_new(conn, [make_balance_sheet(company.id, d, period) for d in dates])
    cash_flow_statements.bulk_insert_new(conn, [make_cash_flow_statement(company.id, d, period) for d in dates])
    financial_metrics.bulk_insert_new(conn, [make_financial_metrics(company.id, d, period) for d in dates])
    conn.commit()
    return company


def chart_data(body: str) -> list[dict]:
    """Every chart's series, as the canvases carry them."""
    return [json.loads(html.unescape(match)) for match in re.findall(r"data-fundamentals='([^']*)'", body)]


async def test_two_companies_over_windows_of_their_own(client, conn):
    seed(conn, "OLDCO", range(2011, 2017), [100, 120, 150, 160, 180, 200])
    seed(conn, "NEWCO", range(2019, 2026), [10, 11, 12, 15, 20, 25, 30])
    async with client as ac:
        response = await ac.get(
            "/compare-fundamentals",
            params={"a": "oldco", "a_from": "2011-12-31", "a_to": "2016-12-31", "b": "NEWCO", "b_from": "2021-12-31", "metrics": "revenue"},
        )
    assert response.status_code == 200
    body = response.text
    assert "OLDCO Holdings" in body and "NEWCO Holdings" in body
    # Each window's own dates head its table, oldest first.
    figures = body[body.index('id="fundamentals-figures"') :]
    assert figures.index("2011-12-31") < figures.index("2016-12-31")
    assert "+100.0%" in body  # OLDCO 100 -> 200
    [revenue] = chart_data(body)
    assert revenue["unit"] == "Year"
    assert revenue["labels"] == [0, 1, 2, 3, 4, 5]
    old, new = revenue["series"]
    assert [point["y"] for point in old["points"]] == [0.0, 20.0, 50.0, 60.0, 80.0, 100.0]
    # NEWCO from 2021: 12 -> 30, five figures, so its line stops a step short.
    assert [point and point["y"] for point in new["points"]] == [0.0, 25.0, 66.667, 108.333, 150.0, None]
    assert new["points"][0] == {"y": 0.0, "value": "12", "date": "2021-12-31"}


async def test_the_result_fragment_names_the_page_url_and_brings_the_dates(client, conn):
    seed(conn, "OLDCO", range(2011, 2014), [100, 120, 150])
    async with client as ac:
        response = await ac.get(
            "/compare-fundamentals/result",
            params={"a": "OLDCO", "a_from": "2012-12-31", "a_to": "", "b": "", "b_from": "", "b_to": "", "period": "annual", "metrics": "revenue,net_income"},
        )
    assert response.status_code == 200
    assert response.headers["HX-Replace-Url"] == "/compare-fundamentals?a=OLDCO&a_from=2012-12-31&period=annual&metrics=revenue,net_income"
    body = response.text
    assert 'id="a-dates" class="contents" hx-swap-oob="true"' in body
    assert 'id="b-dates" class="contents" hx-swap-oob="true"' in body
    assert '<option value="2012-12-31" selected>' in body


async def test_the_page_renders_its_own_dates_without_out_of_band_copies(client, conn):
    seed(conn, "OLDCO", range(2011, 2014), [100, 120, 150])
    async with client as ac:
        response = await ac.get("/compare-fundamentals", params={"a": "OLDCO"})
    assert "hx-swap-oob" not in response.text
    assert response.text.count('id="a-dates"') == 1


async def test_a_date_the_company_does_not_have_in_the_period_is_dropped(client, conn):
    """Chosen for annual figures before a switch to quarterly, it would bound the figures while its select said Earliest."""
    seed(conn, "OLDCO", range(2011, 2014), [100, 120, 150])
    seed(conn, "QTRCO", range(2011, 2014), [10, 11, 12], period="quarter", month=3)
    async with client as ac:
        response = await ac.get(
            "/compare-fundamentals/result",
            params={"a": "OLDCO", "a_from": "2011-12-31", "b": "QTRCO", "b_from": "2012-03-31", "period": "quarter", "metrics": "revenue"},
        )
    # OLDCO has no quarters at all; QTRCO keeps the date it has.
    assert "No quarterly statements stored for OLDCO" in response.text
    assert "a_from" not in response.headers["HX-Replace-Url"]
    assert "b_from=2012-03-31" in response.headers["HX-Replace-Url"]


async def test_the_same_company_twice_is_told_apart_by_its_years(client, conn):
    seed(conn, "OLDCO", range(2011, 2021), list(range(100, 200, 10)))
    async with client as ac:
        response = await ac.get(
            "/compare-fundamentals",
            params={"a": "OLDCO", "a_to": "2014-12-31", "b": "OLDCO", "b_from": "2017-12-31", "metrics": "revenue"},
        )
    labels = [series["label"] for series in chart_data(response.text)[0]["series"]]
    assert labels == ["OLDCO 2011–2014", "OLDCO 2017–2020"]


async def test_an_unknown_ticker_and_a_backwards_window_are_named(client, conn):
    seed(conn, "OLDCO", range(2011, 2014), [100, 120, 150])
    async with client as ac:
        response = await ac.get(
            "/compare-fundamentals",
            params={"a": "OLDCO", "a_from": "2013-12-31", "a_to": "2011-12-31", "b": "NOPE", "metrics": "revenue"},
        )
    assert response.status_code == 200
    assert "OLDCO&#39;s From date is after its To date." in response.text
    assert "No company found with ticker &#39;NOPE&#39;." in response.text


async def test_a_loss_making_start_gets_no_line_and_says_why(client, conn):
    company = companies.insert(conn, make_company(ticker="LOSSCO"))
    income_statements.bulk_insert_new(
        conn, [make_income_statement(company.id, date(2011 + i, 12, 31), net_income=value) for i, value in enumerate((-5, 3, 8))]
    )
    conn.commit()
    async with client as ac:
        response = await ac.get("/compare-fundamentals", params={"a": "LOSSCO", "metrics": "net_income"})
    assert "growth is only measured from a figure above zero" in response.text
    assert "No line to draw" in response.text
    assert chart_data(response.text) == []


async def test_a_ratio_is_charted_as_itself_beside_an_amounts_growth(client, conn):
    company = companies.insert(conn, make_company(ticker="MARGCO"))
    income_statements.bulk_insert_new(
        conn,
        [
            make_income_statement(company.id, date(2011 + i, 12, 31), revenue=revenue, gross_profit_ratio=ratio)
            for i, (revenue, ratio) in enumerate(((100, 0.10), (150, 0.14), (200, 0.12)))
        ],
    )
    conn.commit()
    async with client as ac:
        response = await ac.get("/compare-fundamentals", params={"a": "MARGCO", "metrics": "gross_profit_ratio,revenue"})
    margin, revenue = chart_data(response.text)
    assert margin["kind"] == "percent" and revenue["kind"] == "growth"
    [line] = margin["series"]
    assert [point["y"] for point in line["points"]] == [10.0, 14.0, 12.0]
    assert line["points"][1]["value"] == "14.00%"
    assert line["currency"] is None
    assert [point["y"] for point in revenue["series"][0]["points"]] == [0.0, 50.0, 100.0]
    body = response.text
    assert "+2.0 pts" in body  # where the margin's line ends, 10% to 12%
    assert "The percentage itself, not its growth" in body
    assert "Over each window" in body


async def test_the_page_opens_on_the_default_metrics_and_an_emptied_list_stays_empty(client, conn):
    async with client as ac:
        opened = await ac.get("/compare-fundamentals")
        emptied = await ac.get("/compare-fundamentals/result", params={"metrics": ""})
    assert opened.status_code == 200
    assert '"metrics": ["revenue", "operating_income", "operating_cash_flow", "net_income"]' in opened.text
    assert "Pick two companies above" in opened.text
    assert "Add a metric above to compare" in emptied.text


async def test_the_page_is_in_the_navigation(client):
    async with client as ac:
        response = await ac.get("/compare-fundamentals")
    assert 'href="http://test/compare-fundamentals"' in response.text
