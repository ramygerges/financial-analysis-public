"""
How Consolidated Analysis' limit prices, and the percentages under them, were
worked out - the workings a cell opens when the pointer rests on it.

The fixtures' figures, as in test_price_gaps.py: operating cash flow 28M, D&A
5M, capex 6M, 10M diluted shares, operating income 30M, market cap 600M, and
net cash of 15M - 40M of cash & short-term investments less 25M of long-term
debt - for limit prices of 18.00, 21.00 and 22.50. What matters
most is that the steps end on the figure the table shows, and the percentage
on the one under it, so most of these hold the workings to the table.
"""

import random
from datetime import date

import pytest

from app.services.consolidated_analysis import (
    LIMIT_PRICE_COLUMNS,
    _format_large_number,
    LimitPrice,
    PeriodLength,
    StatementBundle,
    calculate_row,
    limit_prices,
)
from app.services.limit_workings import (
    NO_LENGTH,
    NOT_A_PRICE,
    Step,
    against_todays_price,
    against_year_end_close,
    build_limit_workings,
    limit_workings,
)
from app.services.price_gap import Close, PriceBasis, describe
from tests.fixtures.sample_data import (
    make_balance_sheet,
    make_cash_flow_statement,
    make_financial_metrics,
    make_income_statement,
)

COMPANY_ID = 1
DAY = date(2024, 12, 31)


def bundle(income=None, cashflow=None, metrics=None, balance=None, *, without=()):
    """
    The fixtures' figures, in CNY, less any statement named in `without`. Their
    balance sheet has 40M of cash & short-term investments, no short-term debt
    and 25M of long-term.
    """
    return StatementBundle(
        income_statement=None if "income" in without else make_income_statement(COMPANY_ID, DAY, **{"currency": "CNY", **(income or {})}),
        balance_sheet=None if "balance" in without else make_balance_sheet(COMPANY_ID, DAY, **(balance or {})),
        cash_flow=None if "cashflow" in without else make_cash_flow_statement(COMPANY_ID, DAY, **{"currency": "CNY", **(cashflow or {})}),
        financial_metrics=None if "metrics" in without else make_financial_metrics(COMPANY_ID, DAY, **(metrics or {})),
    )


def lines(workings):
    return [(step.op, step.label, step.value) for step in workings.steps]


def step(workings, label):
    """The first step with this label."""
    return next(found for found in workings.steps if found.label == label)


# ------------------------------------------------------------ the limit price


class TestTheLimitPrice:
    def test_fcf_is_eight_years_of_free_cash_flow_per_share(self):
        fcf = limit_workings(bundle())["Limit Price FCF DAxCapex"]
        assert (fcf.metric, fcf.date) == ("Limit Price FCF DAxCapex", "2024-12-31")
        assert lines(fcf) == [
            ("", "Operating cash flow", "28.00M"),
            ("−", "Average of D&A and capex", "5.50M"),
            ("=", "Free cash flow", "22.50M"),
            ("×", "Years", "8"),
            ("÷", "Diluted shares", "10.00M"),
            ("=", "Limit price", "CNY 18.00"),
        ]
        # Capex is negative in the statement: both are taken as they are spent.
        assert fcf.steps[1].note == "(D&A 5.00M + capex 6.00M) ÷ 2"
        assert fcf.missing == fcf.footnote == ""

    def test_oi_mcap_scales_the_price_to_seven_times_operating_income(self):
        mcap = limit_workings(bundle())["Limit Price OI MCAP"]
        assert lines(mcap) == [
            ("", "Market cap", "600.00M"),
            ("÷", "Diluted shares", "10.00M"),
            ("=", "Price", "60.00"),
            ("×", "Target MC/OI", "7×"),
            ("÷", "MC/OI", "20.00×"),
            ("=", "Limit price", "CNY 21.00"),
        ]
        assert mcap.steps[4].note == "Market cap 600.00M ÷ operating income 30.00M"
        assert mcap.summary == "The price at which market cap would be seven times operating income."

    def test_oi_ev_is_seven_times_operating_income_plus_net_cash_over_the_shares(self):
        """The Ramy enterprise value aimed at, 7 × 30M; plus 40M of cash & short-term investments, less 10M and 25M of debt."""
        ev = limit_workings(bundle(balance={"short_term_debt": 10_000_000}))["Limit Price OI EV"]
        assert lines(ev) == [
            ("", "Operating income", "30.00M"),
            ("×", "Target EV/OI", "7×"),
            ("=", "Target enterprise value", "210.00M"),
            ("+", "Cash & short-term investments", "40.00M"),
            ("−", "Short-term debt", "10.00M"),
            ("−", "Long-term debt", "25.00M"),
            ("=", "Target market cap", "215.00M"),
            ("÷", "Diluted shares", "10.00M"),
            ("=", "Limit price", "CNY 21.50"),
        ]
        assert ev.summary == (
            "The price at which Ramy enterprise value would be seven times operating income."
            " Seven times it, plus net cash, over diluted shares."
        )

    def test_fmps_enterprise_value_plays_no_part(self):
        reported = [limit_workings(bundle(metrics={"enterprise_value": figure}))["Limit Price OI EV"] for figure in (650_000_000, 1, None)]
        assert lines(reported[0]) == lines(reported[1]) == lines(reported[2])

    def test_neither_does_the_market_cap(self):
        """Seven times operating income plus net cash: today's market cap is not in it."""
        without = limit_workings(bundle(without=("metrics",)))["Limit Price OI EV"]
        assert lines(without) == lines(limit_workings(bundle())["Limit Price OI EV"])
        assert without.steps[-1].value == "CNY 22.50"

    def test_more_net_cash_than_market_cap_still_makes_a_price(self):
        """700M of cash less 25M of debt on a 600M market cap - a Ramy EV below zero - and still (210M + 675M) / 10M."""
        case = bundle(balance={"cash_and_short_term_investments": 700_000_000})
        ev = limit_workings(case)["Limit Price OI EV"]
        assert lines(ev)[-3:] == [("=", "Target market cap", "885.00M"), ("÷", "Diluted shares", "10.00M"), ("=", "Limit price", "CNY 88.50")]
        assert calculate_row(case, [], None)["Limit Price OI EV"] == "88.50"

    def test_a_missing_cash_or_debt_figure_is_the_0_its_row_shows(self):
        ev = limit_workings(bundle(balance={"cash_and_short_term_investments": None, "long_term_debt": None}))["Limit Price OI EV"]
        assert lines(ev)[3:7] == [
            ("+", "Cash & short-term investments", "0"),
            ("−", "Short-term debt", "0"),
            ("−", "Long-term debt", "0"),
            ("=", "Target market cap", "210.00M"),
        ]

    def test_without_a_balance_sheet_it_is_not_worked_out(self):
        """No net cash to add: none would pass for a company with no cash or debt."""
        explained = limit_workings(bundle(without=("balance",)))["Limit Price OI EV"]
        assert (explained.steps, explained.missing) == ((), "Not worked out: this date has no balance sheet.")

    def test_each_ends_in_the_currency_its_money_was_reported_in(self):
        workings = limit_workings(bundle(income={"currency": "HKD"}))
        assert workings["Limit Price FCF DAxCapex"].steps[-1].value == "CNY 18.00"
        assert workings["Limit Price OI MCAP"].steps[-1].value == "HKD 21.00"

    def test_the_steps_end_on_the_tables_own_figure_whatever_the_inputs(self):
        """Across zeros, negatives and gaps: the figure the cell shows, or no steps where it says N/A."""
        rng = random.Random(20261116)

        def maybe(value):
            return rng.choice([value, None, 0, -value])

        for _ in range(400):
            case = StatementBundle(
                income_statement=make_income_statement(
                    COMPANY_ID,
                    DAY,
                    operating_income=maybe(rng.randint(1, 10**9)),
                    weighted_average_shs_out_dil=rng.choice([None, 0, 1, 10**7]),
                )
                if rng.random() > 0.15
                else None,
                cash_flow=make_cash_flow_statement(
                    COMPANY_ID,
                    DAY,
                    operating_cash_flow=maybe(rng.randint(1, 10**9)),
                    depreciation_and_amortization=maybe(rng.randint(1, 10**8)),
                    capital_expenditure=maybe(-rng.randint(1, 10**8)),
                )
                if rng.random() > 0.15
                else None,
                financial_metrics=make_financial_metrics(
                    COMPANY_ID,
                    DAY,
                    market_cap=maybe(rng.randint(1, 10**11)),
                    enterprise_value=maybe(rng.randint(1, 10**11)),
                )
                if rng.random() > 0.15
                else None,
                balance_sheet=make_balance_sheet(
                    COMPANY_ID,
                    DAY,
                    cash_and_short_term_investments=maybe(rng.randint(1, 10**10)),
                    short_term_debt=maybe(rng.randint(1, 10**10)),
                    long_term_debt=maybe(rng.randint(1, 10**10)),
                )
                if rng.random() > 0.15
                else None,
            )
            if not any([case.income_statement, case.cash_flow, case.financial_metrics, case.balance_sheet]):
                continue
            multiplier = rng.choice([None, 2.5])
            row = calculate_row(case, [], multiplier)
            workings = limit_workings(case, multiplier)
            for column in LIMIT_PRICE_COLUMNS:
                explained = workings[column]
                if row[column] == "N/A":
                    assert explained.steps == () and explained.missing.startswith("Not worked out"), (column, case)
                else:
                    assert explained.steps[-1].value.split(" ")[-1] == row[column], (column, case)
                    assert explained.missing == ""

    def test_the_price_on_the_way_is_the_tables_price_row(self):
        case = bundle(metrics={"market_cap": 612_345_678})
        assert step(limit_workings(case)["Limit Price OI MCAP"], "Price").value == calculate_row(case, [], None)["Price"]

    def test_with_a_multiplier_the_money_is_multiplied_and_the_percentage_said_to_be_as_reported(self):
        workings = limit_workings(bundle(), 2.0)
        fcf = workings["Limit Price FCF DAxCapex"]
        assert lines(fcf)[0] == ("", "Operating cash flow", "56.00M")
        # Shares are a count: not multiplied. The figure has no currency: the multiplier made it another.
        assert lines(fcf)[-2:] == [("÷", "Diluted shares", "10.00M"), ("=", "Limit price", "36.00")]
        assert fcf.footnote == (
            "Money figures are ×2, the currency multiplier, as in the rest of the table."
            " The percentage is measured on the limit price as reported, CNY 18.00."
        )
        # A multiple is the same either way.
        assert step(workings["Limit Price OI EV"], "Target EV/OI").value == "7×"

    def test_with_a_multiplier_the_ev_price_is_built_from_multiplied_figures(self):
        ev = limit_workings(bundle(balance={"short_term_debt": 10_000_000}), 2.0)["Limit Price OI EV"]
        assert [value for _, _, value in lines(ev)] == [
            "60.00M", "7×", "420.00M", "80.00M", "20.00M", "50.00M", "430.00M", "10.00M", "43.00",
        ]

    def test_each_line_of_the_ev_price_is_one_of_the_tables_rows(self):
        """Operating income, cash & short-term investments, both debts and the EV/OI limit market cap - down to the limit price."""
        rng = random.Random(20261120)
        for _ in range(300):
            balance = {
                field: rng.choice([None, 0, rng.randint(1, 10**10)])
                for field in ("cash_and_short_term_investments", "short_term_debt", "long_term_debt")
            }
            income = {"operating_income": rng.choice([-1, 1]) * rng.randint(1, 10**9)}
            case = bundle(income=income, balance=balance)
            multiplier = rng.choice([None, 0.5])
            row = calculate_row(case, [], multiplier)
            ev = limit_workings(case, multiplier)["Limit Price OI EV"]
            figures = {label: value for _, label, value in lines(ev)}
            rows = {
                "Operating income": "Operating Income",
                "Cash & short-term investments": "Cash & Invest",
                "Short-term debt": "Short Term Debt",
                "Long-term debt": "Long Term Debt",
                "Target market cap": "Limit Market Cap EV/OI",
            }
            assert {label: figures[label] for label in rows} == {label: row[name] for label, name in rows.items()}, (income, balance)
            assert ev.steps[-1].value.split()[-1] == row["Limit Price OI EV"]

    @pytest.mark.parametrize(
        "case, column, missing",
        [
            (bundle(without=("cashflow",)), "Limit Price FCF DAxCapex", "cash flow statement"),
            # A DART filer's cash flow statement, which does not itemise D&A.
            (bundle(cashflow={"depreciation_and_amortization": None}), "Limit Price FCF DAxCapex", "D&A"),
            (bundle(cashflow={"operating_cash_flow": None}, income={"weighted_average_shs_out_dil": None}),
             "Limit Price FCF DAxCapex", "operating cash flow or diluted share count"),
            (bundle(without=("metrics",)), "Limit Price OI MCAP", "market cap"),
            (bundle(without=("balance",)), "Limit Price OI EV", "balance sheet"),
            (bundle(income={"operating_income": None}, metrics={"market_cap": None}),
             "Limit Price OI MCAP", "market cap or operating income"),
            (bundle(without=("income",)), "Limit Price OI EV", "diluted share count or operating income"),
        ],
    )
    def test_without_a_figure_it_says_which_is_missing(self, case, column, missing):
        explained = limit_workings(case)[column]
        assert explained.steps == ()
        assert explained.missing == f"Not worked out: this date has no {missing}."

    def test_three_names_are_listed_with_commas(self):
        explained = limit_workings(bundle(without=("income", "balance")))["Limit Price OI EV"]
        assert explained.missing == "Not worked out: this date has no diluted share count, operating income or balance sheet."

    def test_build_covers_the_dates_the_table_shows(self):
        days = [date(year, 12, 31) for year in (2022, 2023, 2024)]
        workings = build_limit_workings(
            [make_income_statement(COMPANY_ID, day) for day in days],
            [],
            [make_cash_flow_statement(COMPANY_ID, day) for day in days[1:]],
            [],
            from_date=date(2023, 1, 1),
        )
        assert list(workings) == ["2023-12-31", "2024-12-31"]
        assert set(workings["2023-12-31"]) == set(LIMIT_PRICE_COLUMNS)

    def test_as_data_is_plain_for_the_page(self):
        data = limit_workings(bundle())["Limit Price OI MCAP"].as_data()
        assert data["steps"][0] == {"op": "", "label": "Market cap", "value": "600.00M", "note": ""}
        assert set(data) == {"metric", "date", "summary", "steps", "missing", "footnote"}


# ------------------------------------------------- an interim period's, annualized

QUARTER = PeriodLength(3, "Three months after the report before it, 30 Sep 2024")
HALF = PeriodLength(6, "Six months after the report before it, 30 Jun 2024")


def interim(length, **statements):
    """The fixtures' bundle as an interim period of `length`."""
    explained = bundle(**statements)
    explained.length = length
    return explained


class TestAnInterimPeriod:
    def test_a_quarters_free_cash_flow_is_made_a_years_before_the_eight_years(self):
        fcf = limit_workings(interim(QUARTER))["Limit Price FCF DAxCapex"]
        assert fcf.summary.startswith("Eight years of free cash flow per diluted share, a year's being the quarter's × 4.")
        assert lines(fcf) == [
            ("", "Operating cash flow", "28.00M"),
            ("−", "Average of D&A and capex", "5.50M"),
            ("=", "Free cash flow", "22.50M"),
            ("×", "Quarters a year", "4"),
            ("=", "A year's free cash flow", "90.00M"),
            ("×", "Years", "8"),
            ("÷", "Diluted shares", "10.00M"),
            ("=", "Limit price", "CNY 72.00"),
        ]
        # How the quarter was told, under the line that relies on it.
        assert step(fcf, "Quarters a year").note == "Three months after the report before it, 30 Sep 2024"

    def test_a_halfs_operating_income_is_made_a_years_before_the_multiple(self):
        """The MC/OI on the way is of a year's operating income, as the table's multiples are."""
        mcap = limit_workings(interim(HALF))["Limit Price OI MCAP"]
        assert mcap.summary == "The price at which market cap would be seven times a year's operating income: the half year's × 2."
        assert lines(mcap) == [
            ("", "Operating income", "30.00M"),
            ("×", "Halves a year", "2"),
            ("=", "A year's operating income", "60.00M"),
            ("", "Market cap", "600.00M"),
            ("÷", "Diluted shares", "10.00M"),
            ("=", "Price", "60.00"),
            ("×", "Target MC/OI", "7×"),
            ("÷", "MC/OI", "10.00×"),
            ("=", "Limit price", "CNY 42.00"),
        ]
        assert step(mcap, "MC/OI").note == "Market cap 600.00M ÷ a year's operating income 60.00M"

    def test_the_ev_price_annualizes_the_operating_income_and_not_the_net_cash(self):
        """A year's operating income, 120M, × 7 is 840M; the net cash on the day, 15M, is added once."""
        ev = limit_workings(interim(QUARTER))["Limit Price OI EV"]
        assert ev.summary == (
            "The price at which Ramy enterprise value would be seven times a year's operating income: the quarter's × 4."
            " Seven times it, plus net cash, over diluted shares."
        )
        assert lines(ev) == [
            ("", "Operating income", "30.00M"),
            ("×", "Quarters a year", "4"),
            ("=", "A year's operating income", "120.00M"),
            ("×", "Target EV/OI", "7×"),
            ("=", "Target enterprise value", "840.00M"),
            ("+", "Cash & short-term investments", "40.00M"),
            ("−", "Short-term debt", "0"),
            ("−", "Long-term debt", "25.00M"),
            ("=", "Target market cap", "855.00M"),
            ("÷", "Diluted shares", "10.00M"),
            ("=", "Limit price", "CNY 85.50"),
        ]

    @pytest.mark.parametrize("length", [QUARTER, HALF, PeriodLength()])
    @pytest.mark.parametrize("multiplier", [None, 2.0])
    def test_the_steps_end_on_the_tables_own_figure(self, length, multiplier):
        explained = interim(length)
        row = calculate_row(explained, [], multiplier)
        workings = limit_workings(explained, multiplier)
        for column in LIMIT_PRICE_COLUMNS:
            assert workings[column].steps[-1].value.split()[-1] == row[column]
        assert step(workings["Limit Price OI EV"], "Target market cap").value == row["Limit Market Cap EV/OI"]

    def test_with_a_multiplier_the_percentage_is_said_to_be_on_the_annualized_limit_as_reported(self):
        fcf = limit_workings(interim(QUARTER), 2.0)["Limit Price FCF DAxCapex"]
        assert fcf.steps[-1].value == "144.00"
        assert "as reported, CNY 72.00." in fcf.footnote

    def test_with_no_telling_how_long_the_period_is_it_is_not_worked_out(self):
        for explained in limit_workings(interim(PeriodLength(None))).values():
            assert explained.steps == ()
            assert explained.missing == NO_LENGTH

    def test_a_missing_figure_is_said_before_the_length_is(self):
        explained = limit_workings(interim(PeriodLength(None), without=("cashflow",)))["Limit Price FCF DAxCapex"]
        assert explained.missing == "Not worked out: this date has no cash flow statement."

    def test_an_earlier_periods_percentage_is_against_its_own_period_end(self):
        close = Close(day=date(2024, 9, 30), price=12.0, currency="HKD", rates={"CNY": 0.95})
        quarter = against_year_end_close(LimitPrice(72.0, "CNY", QUARTER), close)
        assert quarter.heading == "Against the quarter-end close"
        assert quarter.steps[0] == Step("", "Close on 30 Sep 2024", "HKD 12.00")
        assert against_year_end_close(LimitPrice(42.0, "CNY", HALF), close).heading == "Against the half-year-end close"
        assert against_year_end_close(LimitPrice(42.0, "CNY", HALF), None).missing == (
            "Yahoo has no close near this half-year end to measure it against."
        )


# ------------------------------------------------------------- the percentage

TODAY = date(2026, 9, 21)
POP_MART = PriceBasis(price=16.0, currency="HKD", latest=16.0, latest_date=TODAY, rates={"CNY": 0.9})


class TestThePercentage:
    def test_todays_price_is_brought_into_the_limit_prices_currency_and_measured(self):
        explained = against_todays_price(LimitPrice(18.0, "CNY"), POP_MART)
        assert explained.heading == "Against today's price"
        assert explained.steps == (
            Step("", "Today's price", "HKD 16.00", "Yahoo's latest, 21 Sep 2026"),
            Step("×", "HKD to CNY", "0.9", "Yahoo's latest rate"),
            Step("=", "In CNY", "CNY 14.40"),
            Step("=", "Below the limit price", "20.0%", "(18.00 − 14.40) ÷ 18.00"),
        )
        assert (explained.verdict, explained.undervalued) == ("20% undervalued", True)

    def test_a_typed_price_is_yours_and_one_above_the_limit_is_overvalued(self):
        basis = PriceBasis(price=24.0, currency="HKD", typed=True, latest=16.0, latest_date=TODAY, rates={"CNY": 0.9})
        explained = against_todays_price(LimitPrice(18.0, "CNY"), basis)
        assert explained.heading == "Against your price"
        assert explained.steps[0] == Step("", "Your price", "HKD 24.00")
        assert explained.steps[-1] == Step("=", "Above the limit price", "20.0%", "(18.00 − 21.60) ÷ 18.00")
        assert (explained.verdict, explained.undervalued) == ("20% overvalued", False)

    def test_a_price_typed_in_the_limit_prices_currency_is_shown_as_typed(self):
        """CNY 21.60 typed is held as HKD 24.00 at 0.9 - but shown as the CNY 21.60 it was."""
        basis = PriceBasis(price=24.0, currency="HKD", typed=True, latest=16.0, latest_date=TODAY, rates={"CNY": 0.9})
        explained = against_todays_price(LimitPrice(18.0, "CNY"), basis, typed_currency="CNY")
        assert explained.steps == (
            Step("", "Your price", "CNY 21.60"),
            Step("=", "Above the limit price", "20.0%", "(18.00 − 21.60) ÷ 18.00"),
        )
        # A limit price in another currency still takes it the long way.
        other = against_todays_price(LimitPrice(18.0, "USD"), PriceBasis(
            price=24.0, currency="HKD", typed=True, rates={"CNY": 0.9, "USD": 0.13}), typed_currency="CNY")
        assert other.steps[0] == Step("", "Your price", "HKD 24.00")

    def test_one_currency_needs_no_conversion(self):
        basis = PriceBasis(price=15.0, currency="USD", latest=15.0, latest_date=TODAY, rates={"USD": 1.0})
        explained = against_todays_price(LimitPrice(18.0, "USD"), basis)
        assert [step.label for step in explained.steps] == ["Today's price", "Below the limit price"]
        assert explained.verdict == "17% undervalued"

    def test_an_earlier_year_is_measured_against_its_close_at_that_days_rate(self):
        close = Close(day=date(2023, 12, 29), price=12.0, currency="HKD", rates={"CNY": 0.95})
        explained = against_year_end_close(LimitPrice(18.0, "CNY"), close)
        assert explained.heading == "Against the year-end close"
        assert explained.steps[:3] == (
            Step("", "Close on 29 Dec 2023", "HKD 12.00"),
            Step("×", "HKD to CNY", "0.95", "Yahoo's rate on 29 Dec 2023"),
            Step("=", "In CNY", "CNY 11.40"),
        )
        assert explained.verdict == "37% undervalued"

    def test_pence_are_made_pounds_before_anything_else(self):
        close = Close(day=date(2023, 12, 29), price=1500.0, currency="GBp", rates={"USD": 1.25})
        explained = against_year_end_close(LimitPrice(20.0, "USD"), close)
        assert [(step.op, step.label, step.value) for step in explained.steps[:5]] == [
            ("", "Close on 29 Dec 2023", "GBp 1,500.00"),
            ("÷", "GBp per GBP", "100"),
            ("=", "In GBP", "GBP 15.00"),
            ("×", "GBP to USD", "1.25"),
            ("=", "In USD", "USD 18.75"),
        ]
        assert explained.verdict == "6% undervalued"

    def test_a_penny_price_keeps_four_figures(self):
        basis = PriceBasis(price=1.33, currency="HKD", latest=1.33, latest_date=TODAY, rates={"USD": 0.1275})
        explained = against_todays_price(LimitPrice(0.19123, "USD"), basis)
        assert explained.steps[2].value == "USD 0.1696"
        assert explained.steps[-1].note == "(0.1912 − 0.1696) ÷ 0.1912"

    def test_without_a_rate_it_gets_as_far_as_it_can_and_says_why(self):
        basis = PriceBasis(price=16.0, currency="HKD", latest=16.0, latest_date=TODAY, rates={"CNY": None})
        explained = against_todays_price(LimitPrice(18.0, "CNY"), basis)
        assert [step.label for step in explained.steps] == ["Today's price"]
        assert explained.missing == "Yahoo has no HKD to CNY rate, so the price can't be brought into CNY."
        assert explained.verdict == ""

    def test_a_limit_price_of_zero_or_less_is_not_measured(self):
        assert against_todays_price(LimitPrice(-4.0, "CNY"), POP_MART).missing == NOT_A_PRICE
        assert against_year_end_close(LimitPrice(0.0, "CNY"), None).missing == NOT_A_PRICE

    def test_without_a_limit_price_there_is_nothing_to_add(self):
        """Its own workings already say what it lacked."""
        assert against_todays_price(LimitPrice(None, "CNY"), POP_MART) is None
        assert against_year_end_close(LimitPrice(None, "CNY"), None) is None

    def test_without_a_price_it_says_why(self):
        nothing = PriceBasis(price=None, currency="HKD")
        assert against_todays_price(LimitPrice(18.0, "CNY"), nothing).missing == (
            "Yahoo has no price for this stock. Type one in above the table."
        )
        refused = PriceBasis(price=None, currency="HKD", notice="A price has to be more than zero.")
        assert against_todays_price(LimitPrice(18.0, "CNY"), refused).missing == "A price has to be more than zero."
        assert against_year_end_close(LimitPrice(18.0, "CNY"), None).missing == (
            "Yahoo has no close near this year end to measure it against."
        )

    def test_the_verdict_is_the_cells_whatever_the_price(self):
        """The cell's percentage is PriceBasis.gap's - the workings must come to the same."""
        rng = random.Random(20261117)
        for _ in range(300):
            currency = rng.choice(["HKD", "GBp", "CNY"])
            basis = PriceBasis(
                price=rng.uniform(0.01, 500),
                currency=currency,
                latest_date=TODAY,
                rates={"CNY": rng.choice([None, rng.uniform(0.05, 10)]), "GBP": 1.0 if currency == "GBp" else 0.1},
            )
            limit = LimitPrice(rng.choice([None, rng.uniform(-50, 500)]), rng.choice(["CNY", "GBP"]))
            explained = against_todays_price(limit, basis)
            if limit.value is None:
                assert explained is None
            else:
                assert explained.verdict == describe(basis.gap(limit.value, limit.currency)), (limit, basis)
