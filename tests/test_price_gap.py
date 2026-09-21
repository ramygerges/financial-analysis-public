"""
The arithmetic of "X% undervalued" (app/services/price_gap.py): how far a price
is below a value, measured against the value, and getting a price quoted in one
currency - or in pence - into the currency the value is in first.

Pure functions, so no database and no network.
"""

from datetime import date, timedelta

import pytest

from app.services.price_gap import (
    Close,
    PriceBasis,
    close_on_or_before,
    convert,
    describe,
    gap,
    in_major_units,
    plain_number,
    rounded_price,
    same_price,
)


class TestGap:
    def test_a_price_below_the_value_is_undervalued_by_its_share_of_the_value(self):
        assert gap(100, 80) == pytest.approx(20)

    def test_a_price_above_the_value_is_overvalued_by_how_far_it_exceeds_it(self):
        assert gap(100, 120) == pytest.approx(-20)

    def test_a_price_three_times_the_value_is_two_hundred_percent_overvalued(self):
        assert gap(10, 30) == pytest.approx(-200)

    def test_however_cheap_the_price_it_is_never_more_than_one_hundred_percent_undervalued(self):
        assert 99 < gap(100, 0.01) < 100

    @pytest.mark.parametrize(
        "value, price",
        [(None, 10), (10, None), (0, 10), (-5, 10), (10, 0), (10, -1)],
        ids=["no value", "no price", "zero value", "negative value", "zero price", "negative price"],
    )
    def test_there_is_no_percentage_without_something_to_measure_against(self, value, price):
        """A negative limit price - years of negative cash flow - is no price at all, not a bargain."""
        assert gap(value, price) is None


class TestDescribe:
    @pytest.mark.parametrize(
        "percent, words",
        [
            (20.4, "20% undervalued"),
            (-35.2, "35% overvalued"),
            (-1234.4, "1,234% overvalued"),
            (0.0, "0% undervalued"),
            (None, ""),
        ],
    )
    def test_the_words_under_a_value(self, percent, words):
        assert describe(percent) == words


class TestMinorUnits:
    @pytest.mark.parametrize(
        "amount, currency, expected",
        [
            (3836, "GBp", (38.36, "GBP")),
            (3836, "GBX", (38.36, "GBP")),
            (12050, "ZAc", (120.50, "ZAR")),
            (4200, "ILA", (42.0, "ILS")),
        ],
    )
    def test_a_price_in_pence_or_cents_is_turned_into_the_currency_it_is_a_fraction_of(self, amount, currency, expected):
        converted, major = in_major_units(amount, currency)
        assert (round(converted, 6), major) == expected

    @pytest.mark.parametrize("currency", ["HKD", "GBP", "USD", None])
    def test_anything_else_comes_back_as_it_was(self, currency):
        assert in_major_units(155.1, currency) == (155.1, currency)


class TestPlainNumber:
    @pytest.mark.parametrize(
        "value, text",
        [
            (155.10000610351562, "155.1"),
            (1.3300000429153442, "1.33"),
            (39400.0, "39400"),
            (3836.0, "3836"),
            (0.00012, "0.00012"),
            (1234567.8, "1234568"),
            (0, "0"),
        ],
    )
    def test_a_price_as_a_person_would_type_it(self, value, text):
        """Yahoo's closes carry float noise past the seventh digit; the box should not."""
        assert plain_number(value) == text

    def test_fewer_digits_for_a_rate(self):
        assert plain_number(0.127467, 4) == "0.1275"

    @pytest.mark.parametrize("value", [None, float("nan"), float("inf")])
    def test_nothing_that_is_not_a_number(self, value):
        assert plain_number(value) is None


class TestSamePrice:
    def test_yahoos_price_rounded_for_the_box_is_still_yahoos_price(self):
        assert same_price(155.1, 155.10000610351562)

    def test_a_cent_apart_is_a_different_price(self):
        assert not same_price(155.1, 155.11)

    def test_nothing_is_the_same_as_nothing(self):
        assert not same_price(None, 155.1)
        assert not same_price(None, None)


class TestPriceBasis:
    def test_a_price_in_the_values_own_currency_is_compared_as_it_is(self):
        basis = PriceBasis(price=15.0, currency="USD")
        assert basis.in_currency("USD") == 15.0
        assert basis.gap(18.0, "USD") == pytest.approx(100 / 6)

    def test_a_price_in_another_currency_is_converted_into_the_values_first(self):
        """Pop Mart: CNY statements, an HKD price. Unconverted, the gap would be off by the rate."""
        basis = PriceBasis(price=16.0, currency="HKD", rates={"CNY": 0.9})
        assert basis.in_currency("CNY") == pytest.approx(14.4)
        assert basis.gap(18.0, "CNY") == pytest.approx(20)

    def test_a_price_in_pence_is_compared_in_pounds_without_any_rate(self):
        basis = PriceBasis(price=2000.0, currency="GBp")
        assert basis.major_currency == "GBP"
        assert basis.in_currency("GBP") == pytest.approx(20.0)

    def test_a_price_in_pence_is_converted_from_pounds_into_anything_else(self):
        basis = PriceBasis(price=2000.0, currency="GBp", rates={"USD": 1.25})
        assert basis.in_currency("USD") == pytest.approx(25.0)

    def test_without_a_rate_there_is_no_comparison(self):
        basis = PriceBasis(price=16.0, currency="HKD", rates={"CNY": None})
        assert basis.in_currency("CNY") is None
        assert basis.in_currency("USD") is None
        assert basis.gap(18.0, "CNY") is None

    def test_without_a_price_there_is_no_comparison(self):
        basis = PriceBasis(price=None, currency="HKD", latest=None, latest_date=None)
        assert basis.gap(18.0, "HKD") is None

    def test_a_value_of_unknown_currency_is_not_compared(self):
        assert PriceBasis(price=16.0, currency="HKD").in_currency(None) is None

    @pytest.mark.parametrize(
        "currency, rates, into, factor",
        [("GBp", {}, "GBP", 0.01), ("HKD", {"CNY": 0.9}, "CNY", 0.9), ("HKD", {}, "HKD", 1.0), ("HKD", {}, "CNY", None)],
        ids=["a penny", "a Hong Kong dollar", "its own currency", "no rate"],
    )
    def test_the_factor_is_what_one_unit_of_the_price_is_worth_in_another(self, currency, rates, into, factor):
        assert PriceBasis(price=1.0, currency=currency, rates=rates).factor(into) == factor

    def test_it_remembers_yahoos_price_beside_a_typed_one(self):
        basis = PriceBasis(price=150.0, currency="HKD", typed=True, latest=155.1, latest_date=date(2026, 9, 21))
        assert (basis.price, basis.latest, basis.typed) == (150.0, 155.1, True)


class TestCloseOnOrBefore:
    CLOSES = {date(2023, 12, 28): 11.5, date(2023, 12, 29): 12.0, date(2024, 1, 2): 12.5}

    def test_without_a_day_it_is_the_latest(self):
        assert close_on_or_before(self.CLOSES, None) == (date(2024, 1, 2), 12.5)

    def test_on_a_trading_day_it_is_that_days(self):
        assert close_on_or_before(self.CLOSES, date(2023, 12, 28)) == (date(2023, 12, 28), 11.5)

    def test_on_a_holiday_it_is_the_last_one_before(self):
        assert close_on_or_before(self.CLOSES, date(2023, 12, 31)) == (date(2023, 12, 29), 12.0)

    def test_before_the_first_there_is_none(self):
        assert close_on_or_before(self.CLOSES, date(2023, 12, 1)) is None

    def test_one_further_back_than_the_window_is_none(self):
        assert close_on_or_before(self.CLOSES, date(2024, 3, 31), timedelta(days=10)) is None
        assert close_on_or_before(self.CLOSES, date(2024, 1, 8), timedelta(days=10)) == (date(2024, 1, 2), 12.5)

    def test_nothing_to_look_in_is_none(self):
        assert close_on_or_before({}, None) is None


class TestConvert:
    def test_into_its_own_currency_it_is_unchanged(self):
        assert convert(16.0, "HKD", {}, "HKD") == 16.0

    def test_into_another_at_the_rate_given(self):
        assert convert(16.0, "HKD", {"CNY": 0.9}, "CNY") == pytest.approx(14.4)

    def test_pence_become_pounds_first(self):
        assert convert(2000.0, "GBp", {"USD": 1.25}, "USD") == pytest.approx(25.0)

    @pytest.mark.parametrize("amount, into, rates", [(None, "CNY", {"CNY": 0.9}), (16.0, None, {}), (16.0, "CNY", {})])
    def test_without_everything_it_needs_there_is_nothing(self, amount, into, rates):
        assert convert(amount, "HKD", rates, into) is None


class TestClose:
    def test_a_year_end_close_is_converted_at_its_own_days_rate(self):
        close = Close(day=date(2023, 12, 29), price=12.0, currency="HKD", rates={"CNY": 0.95})
        assert close.in_currency("CNY") == pytest.approx(11.4)
        assert close.gap(18.0, "CNY") == pytest.approx((18 - 11.4) / 18 * 100)

    def test_without_that_days_rate_there_is_no_comparison(self):
        close = Close(day=date(2023, 12, 29), price=12.0, currency="HKD", rates={"CNY": None})
        assert close.gap(18.0, "CNY") is None


class TestRoundedPrice:
    @pytest.mark.parametrize(
        "value, text",
        [(132.2847, "132.28"), (0.16953914, "0.1695"), (18.0, "18"), (12345.678, "12345.68"), (0.00012345, "0.0001234")],
    )
    def test_a_converted_price_reads_like_a_price(self, value, text):
        """To the cent from 1 up; four significant figures under it, where a cent is most of the price."""
        assert rounded_price(value) == text

    @pytest.mark.parametrize("value", [None, float("nan")])
    def test_nothing_that_is_not_a_number(self, value):
        assert rounded_price(value) is None
