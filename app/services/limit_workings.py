"""
How each of Consolidated Analysis' limit prices was reached, and the percentage
under it - the workings that open when the pointer rests on one in the
Valuation table (static/js/limit-workings.js).

Two halves, from the two requests the page already makes:

- THE LIMIT PRICE, from the statements alone, rendered with the table: the
  formula's own inputs, one operation a line, down to the figure the cell
  shows. Money figures carry the currency multiplier, like every other row.
- THE PERCENTAGE, from the price it was measured against, rendered with the
  price box's fragment once Yahoo answers: that price, brought into the limit
  price's currency the way price_gap.convert brings it, and the gap itself.

Neither half works anything out afresh where it matters. The limit price at
the foot of the steps is the table's own formula (consolidated_analysis'
`_limit_price_*`), and the percentage is price_gap's - the steps above each
lay the same arithmetic out, and tests/test_limit_workings.py holds them to it.
"""

from dataclasses import asdict, dataclass

from app.services.consolidated_analysis import (
    LIMIT_PRICE_COLUMNS,
    LimitPrice,
    StatementBundle,
    _format_decimal,
    _format_large_number,
    _limit_price_fcf_da_capex,
    _limit_price_oi_ev,
    _limit_price_oi_mcap,
    _v,
    bundles_in_range,
    limit_prices,
    safe_multiply,
)
from app.services.price_gap import MINOR_UNITS, Close, PriceBasis, convert, describe, gap, in_major_units, plain_number

# What the formulas multiply by: eight years of free cash flow, and seven times
# operating income. Shown in the steps; the formulas have their own.
FCF_PERIODS = 8
OI_MULTIPLE = 7


@dataclass(frozen=True, slots=True)
class Step:
    """
    One line of workings. `op` is how it meets the lines above - "" starts the
    sum, "=" is what they come to - and `value` is the figure as shown. `note`
    says how that figure was itself reached, in a line beneath it.
    """

    op: str
    label: str
    value: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class LimitWorkings:
    """How one cell's limit price was reached - or, with no steps, what it lacked."""

    metric: str
    date: str
    summary: str
    steps: tuple[Step, ...] = ()
    # Why there are no steps: what the formula needed that this date has none of.
    missing: str = ""
    footnote: str = ""

    def as_data(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class GapWorkings:
    """How the percentage under a limit price was reached - or why there is none."""

    heading: str
    steps: tuple[Step, ...] = ()
    # As the cell says it, "20% undervalued", and which way.
    verdict: str = ""
    undervalued: bool | None = None
    missing: str = ""

    def as_data(self) -> dict:
        return asdict(self)


def _money(value) -> str:
    """As the table shows money and share counts: 28.00M."""
    return _format_large_number(float(value))


def _multiple(value: float) -> str:
    """As the table shows EV/OI, with its ×."""
    return f"{_format_decimal(value)}×"


def _price(value: float) -> str:
    """A price to measure with: to the cent from 1 up, four significant figures under it."""
    return f"{value:,.2f}" if abs(value) >= 1 else plain_number(value, 4)


def _lacking(names: list[str]) -> str:
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
    return f"Not worked out: this date has no {listed}."


def _limit_line(value: float, currency: str | None, multiplied: bool) -> Step:
    """The foot of the steps - the cell's own figure, and its currency unless a multiplier changed it."""
    figure = _format_decimal(value)
    return Step("=", "Limit price", f"{currency} {figure}" if currency and not multiplied else figure)


def _fcf_workings(bundle: StatementBundle, multiplier: float, multiplied: bool, periods: str) -> tuple:
    """(summary, steps, missing) for Limit Price FCF DAxCapex."""
    is_data, cf_data = bundle.income_statement, bundle.cash_flow
    summary = (
        f"Eight {periods} of free cash flow per diluted share. Free cash flow here is"
        " operating cash flow less the average of D&A and capex."
    )
    value = _limit_price_fcf_da_capex(cf_data, is_data, multiplier)
    if value is None:
        lacking = []
        if cf_data is None:
            lacking.append("cash flow statement")
        else:
            if not _v(cf_data, "operating_cash_flow"):
                lacking.append("operating cash flow")
            if _v(cf_data, "depreciation_and_amortization") is None:
                lacking.append("D&A")
        if not _v(is_data, "weighted_average_shs_out_dil"):
            lacking.append("diluted share count")
        return summary, (), _lacking(lacking)

    operating = safe_multiply(_v(cf_data, "operating_cash_flow"), multiplier)
    da = abs(safe_multiply(_v(cf_data, "depreciation_and_amortization"), multiplier))
    capex = abs(safe_multiply(_v(cf_data, "capital_expenditure") or 0, multiplier))
    average = (da + capex) / 2
    steps = (
        Step("", "Operating cash flow", _money(operating)),
        Step("−", "Average of D&A and capex", _money(average), f"(D&A {_money(da)} + capex {_money(capex)}) ÷ 2"),
        Step("=", "Free cash flow", _money(operating - average)),
        Step("×", periods.capitalize(), str(FCF_PERIODS)),
        Step("÷", "Diluted shares", _money(_v(is_data, "weighted_average_shs_out_dil"))),
        _limit_line(value, _v(cf_data, "currency"), multiplied),
    )
    return summary, steps, ""


def _oi_workings(bundle: StatementBundle, multiplier: float, multiplied: bool, against_ev: bool) -> tuple:
    """(summary, steps, missing) for Limit Price OI EV, or with `against_ev` false OI MCAP."""
    is_data, fm_data = bundle.income_statement, bundle.financial_metrics
    measure, ratio = ("enterprise value", "EV/OI") if against_ev else ("market cap", "MC/OI")
    summary = f"The price at which {measure} would be seven times operating income."
    formula = _limit_price_oi_ev if against_ev else _limit_price_oi_mcap
    value = formula(fm_data, is_data, multiplier)
    if value is None:
        lacking = [
            name
            for name, present in (
                ("market cap", _v(fm_data, "market_cap")),
                ("diluted share count", _v(is_data, "weighted_average_shs_out_dil")),
                ("operating income", _v(is_data, "operating_income")),
                ("enterprise value", _v(fm_data, "enterprise_value") if against_ev else True),
            )
            if not present
        ]
        return summary, (), _lacking(lacking)

    market_cap = safe_multiply(_v(fm_data, "market_cap"), multiplier)
    shares = _v(is_data, "weighted_average_shs_out_dil")
    operating_income = safe_multiply(_v(is_data, "operating_income"), multiplier)
    price = (
        Step("", "Market cap", _money(market_cap)),
        Step("÷", "Diluted shares", _money(shares)),
        Step("=", "Price", _format_decimal(market_cap / shares)),
        Step("×", f"Target {ratio}", f"{OI_MULTIPLE}×"),
    )
    limit = _limit_line(value, _v(is_data, "currency"), multiplied)
    if not against_ev:
        multiple = Step(
            "÷", ratio, _multiple(market_cap / operating_income),
            f"Market cap {_money(market_cap)} ÷ operating income {_money(operating_income)}",
        )
        return summary, (*price, multiple, limit), ""

    # The enterprise value is worked out first, in a sum of its own, and its
    # multiple of operating income carried down into the price's.
    enterprise_value = safe_multiply(_v(fm_data, "enterprise_value"), multiplier)
    multiple = _multiple(enterprise_value / operating_income)
    steps = (
        *_enterprise_value_steps(bundle, multiplier),
        Step("÷", "Operating income", _money(operating_income)),
        Step("=", "EV/OI", multiple),
        *price,
        Step("÷", "EV/OI", multiple),
        limit,
    )
    return summary, steps, ""


def _enterprise_value_steps(bundle: StatementBundle, multiplier: float) -> tuple[Step, ...]:
    """
    How the enterprise value the formula divides by was reached: market cap,
    plus total debt, less cash and cash equivalents - FMP's definition, which
    derived_metrics computes it by for the sources that don't serve one - or
    plus net debt where the balance sheet has only that.

    It ends on the stored figure, the one the formula uses, whatever the
    balance sheet says: about 3% of FMP's don't come to the sum of its lines,
    and an "Other" line says by how much rather than showing a total the table
    never used - when the difference shows at all at the precision the figures
    are shown to, 157.85B either way not being worth a line of 62.00K. With no
    debt on the balance sheet there is nothing to build it from, and it is
    shown as reported.
    """
    fm_data, bs_data = bundle.financial_metrics, bundle.balance_sheet
    reported = _v(fm_data, "enterprise_value")
    market_cap = _v(fm_data, "market_cap")
    total_debt, net_debt = _v(bs_data, "total_debt"), _v(bs_data, "net_debt")
    cash = _v(bs_data, "cash_and_cash_equivalents")

    if total_debt is not None:
        lines = [("+", "Total debt", total_debt)]
        if cash is not None:
            lines.append(("−", "Cash & equivalents", cash))
        built = market_cap + total_debt - (cash or 0)
    elif net_debt is not None:
        lines = [("+" if net_debt >= 0 else "−", "Net debt" if net_debt >= 0 else "Net cash", abs(net_debt))]
        built = market_cap + net_debt
    else:
        why = "no balance sheet" if bs_data is None else "no debt on its balance sheet"
        return (Step("", "Enterprise value", _money(safe_multiply(reported, multiplier)), f"As reported: this date has {why} to build it from"),)

    steps = [Step("", "Market cap", _money(safe_multiply(market_cap, multiplier)))]
    steps += [Step(op, label, _money(safe_multiply(amount, multiplier))) for op, label, amount in lines]
    other = reported - built
    if _money(safe_multiply(built, multiplier)) != _money(safe_multiply(reported, multiplier)):
        steps.append(
            Step(
                "+" if other > 0 else "−",
                "Other",
                _money(safe_multiply(abs(other), multiplier)),
                "In the reported enterprise value, beyond the balance sheet's debt and cash",
            )
        )
    steps.append(Step("=", "Enterprise value", _money(safe_multiply(reported, multiplier))))
    return tuple(steps)


def limit_workings(
    bundle: StatementBundle, conversion_multiplier: float | None = None, period: str = "annual"
) -> dict[str, LimitWorkings]:
    """A fiscal date's three limit prices, each as it was worked out, keyed by column."""
    multiplied = conversion_multiplier is not None
    multiplier = 1.0 if conversion_multiplier is None else float(conversion_multiplier)
    periods = "years" if period == "annual" else "quarters"
    fiscal_date = (
        (bundle.income_statement or bundle.balance_sheet or bundle.cash_flow or bundle.financial_metrics)
        .fiscal_date.strftime("%Y-%m-%d")
    )
    reported = limit_prices(bundle)
    worked = {
        "Limit Price FCF DAxCapex": _fcf_workings(bundle, multiplier, multiplied, periods),
        "Limit Price OI MCAP": _oi_workings(bundle, multiplier, multiplied, against_ev=False),
        "Limit Price OI EV": _oi_workings(bundle, multiplier, multiplied, against_ev=True),
    }

    result = {}
    for column in LIMIT_PRICE_COLUMNS:
        summary, steps, missing = worked[column]
        footnote = ""
        if multiplied and steps:
            footnote = f"Money figures are ×{multiplier:g}, the currency multiplier, as in the rest of the table."
            limit = reported[column]
            if period == "annual" and limit.value is not None and limit.value > 0:
                as_reported = f"{limit.currency} {_price(limit.value)}" if limit.currency else _price(limit.value)
                footnote += f" The percentage is measured on the limit price as reported, {as_reported}."
        result[column] = LimitWorkings(column, fiscal_date, summary, steps, missing, footnote)
    return result


def build_limit_workings(
    income_statements,
    balance_sheets,
    cash_flows,
    financial_metrics,
    from_date=None,
    to_date=None,
    conversion_multiplier: float | None = None,
    period: str = "annual",
) -> dict[str, dict[str, LimitWorkings]]:
    """{fiscal date as the table shows it -> its limit prices' workings}, for the dates the table shows."""
    workings = {}
    for bundle in bundles_in_range(income_statements, balance_sheets, cash_flows, financial_metrics, from_date, to_date):
        explained = limit_workings(bundle, conversion_multiplier, period)
        workings[next(iter(explained.values())).date] = explained
    return workings


# ------------------------------------------------------------ the percentage


def _measured(
    limit: LimitPrice,
    price: float,
    currency: str | None,
    rates: dict[str, float | None],
    heading: str,
    first: Step,
    rate_note: str,
) -> GapWorkings:
    """
    `price`, quoted in `currency`, into the limit price's currency - out of a
    minor unit first, then at the rate - and how far it is below the limit.
    """
    steps = [first]
    amount, major = in_major_units(price, currency)
    if major != currency:
        steps += [
            Step("÷", f"{currency} per {major}", str(MINOR_UNITS[currency][1])),
            Step("=", f"In {major}", f"{major} {_price(amount)}"),
        ]

    into = limit.currency
    compared = convert(price, currency, rates, into)
    if compared is None:
        if into is None:
            missing = "The statements don't say what currency they're in, so the price can't be brought into it."
        elif major is None:
            missing = f"Yahoo doesn't say what currency the price is in, so it can't be brought into {into}."
        else:
            missing = f"Yahoo has no {major} to {into} rate, so the price can't be brought into {into}."
        return GapWorkings(heading, tuple(steps), missing=missing)
    if into != major:
        steps += [
            Step("×", f"{major} to {into}", plain_number(rates[into], 5), rate_note),
            Step("=", f"In {into}", f"{into} {_price(compared)}"),
        ]

    return _gap(limit, compared, heading, steps)


def _gap(limit: LimitPrice, compared: float, heading: str, steps: list[Step]) -> GapWorkings:
    """How far `compared`, a price in the limit price's own currency, is below it - after `steps`."""
    percent = gap(limit.value, compared)
    if percent is None:
        return GapWorkings(heading, tuple(steps), missing="A price of zero has nothing to measure against.")
    steps.append(
        Step(
            "=",
            "Below the limit price" if percent >= 0 else "Above the limit price",
            f"{abs(percent):.1f}%",
            f"({_price(limit.value)} − {_price(compared)}) ÷ {_price(limit.value)}",
        )
    )
    return GapWorkings(heading, tuple(steps), verdict=describe(percent), undervalued=percent >= 0)


def _quoted(price: float, currency: str | None) -> str:
    return f"{currency} {_price(price)}" if currency else _price(price)


# A negative limit price - eight years of negative free cash flow - is no price
# at all, and price_gap.gap gives it no percentage.
NOT_A_PRICE = "A limit price of zero or less is no price to measure against."


def against_todays_price(limit: LimitPrice, basis: PriceBasis, typed_currency: str | None = None) -> GapWorkings | None:
    """
    The latest year's percentage: against the price in the box, typed or
    Yahoo's latest. None without a limit price - its own workings say why.

    `typed_currency` is the one a typed price was typed in, when not the one
    the stock trades in. The basis holds it converted into that one, but a
    price typed in the limit price's own currency is shown as it was typed,
    not taken there and back again.
    """
    if limit.value is None:
        return None
    heading = "Against your price" if basis.typed else "Against today's price"
    if limit.value <= 0:
        return GapWorkings(heading, missing=NOT_A_PRICE)
    if basis.price is None:
        return GapWorkings(heading, missing=basis.notice or "Yahoo has no price for this stock. Type one in above the table.")
    if basis.typed and typed_currency and typed_currency == limit.currency:
        compared = basis.in_currency(typed_currency)
        if compared is not None:
            return _gap(limit, compared, heading, [Step("", "Your price", _quoted(compared, typed_currency))])
    note = f"Yahoo's latest, {basis.latest_date:%-d %b %Y}" if basis.latest_date and not basis.typed else ""
    first = Step("", "Your price" if basis.typed else "Today's price", _quoted(basis.price, basis.currency), note)
    return _measured(limit, basis.price, basis.currency, basis.rates, heading, first, "Yahoo's latest rate")


def against_year_end_close(limit: LimitPrice, close: Close | None) -> GapWorkings | None:
    """
    An earlier year's percentage: against what the stock closed at on that
    year end, at that day's rate. None without a limit price.
    """
    if limit.value is None:
        return None
    heading = "Against the year-end close"
    if limit.value <= 0:
        return GapWorkings(heading, missing=NOT_A_PRICE)
    if close is None:
        return GapWorkings(heading, missing="Yahoo has no close near this year end to measure it against.")
    day = f"{close.day:%-d %b %Y}"
    first = Step("", f"Close on {day}", _quoted(close.price, close.currency))
    return _measured(limit, close.price, close.currency, close.rates, heading, first, f"Yahoo's rate on {day}")
