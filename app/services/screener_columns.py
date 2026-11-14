"""
The Company Screener's columns, and how the order and visibility saved for
them (app/db/repositories/screener_columns.py) become the table on the page.

Ticker is pinned first: it is the link to each company, and the one column
both tables - the results and their Hidden columns - are read by. Every other
column can be dragged anywhere after it, and hidden, which lists it under
Hidden columns below the results instead, a tick away from coming back.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    # What its header sorts by - a key of app/db/repositories/screener.py's
    # SORT_COLUMNS - or None for a column that does not sort.
    sort_key: str | None
    align: str = "right"
    # Words for the header's hover, where the label alone would leave a doubt.
    note: str | None = None


PINNED = Column("ticker", "Ticker", "ticker", align="left")

# The default order, left to right after Ticker.
COLUMNS = (
    Column("name", "Company", "name", align="left"),
    Column("fiscal_date", "Fiscal date", "fiscal_date"),
    Column(
        "market_cap",
        "Market cap (USD)",
        "market_cap",
        note="Converted from the currency the company reports in, at that currency's rate on the fiscal date",
    ),
    Column("revenue", "Revenue", "revenue", note="In the currency the company reports in"),
    Column("operating_income", "Op. income", "operating_income", note="In the currency the company reports in"),
    Column("pe_ratio", "PE", "pe_ratio"),
    Column("ev_oi", "EV/OI", "ev_oi"),
    Column("roce", "ROCE", "roce"),
    Column("net_profit_margin", "Net margin", "net_profit_margin"),
    Column("shares_buyback_cagr_5y", "5y share CAGR", "shares_buyback_cagr_5y"),
    Column("statement_currency", "Reported in", None, note="The currency the company's statements are in"),
    Column("seen", "Seen", None),
)

BY_KEY = {column.key: column for column in COLUMNS}
DEFAULT_ORDER = [column.key for column in COLUMNS]

# Columns that start under Hidden columns: what revenue and operating income
# are in, worth a look now and then rather than on every row.
DEFAULT_HIDDEN = frozenset({"statement_currency"})


def arrange(saved: list[str]) -> list[str]:
    """
    Every column, in the order saved - with any column the saved order does
    not know, one the code added since, beside the column it follows by
    default rather than left out. Keys the code no longer has are dropped.
    """
    order = [key for key in dict.fromkeys(saved) if key in BY_KEY]
    for index, key in enumerate(DEFAULT_ORDER):
        if key in order:
            continue
        before = DEFAULT_ORDER[index - 1] if index else None
        order.insert(order.index(before) + 1 if before in order else 0, key)
    return order


def is_whole_order(keys: list[str]) -> bool:
    """Whether `keys` names every movable column exactly once - what a save must post."""
    return len(keys) == len(DEFAULT_ORDER) and set(keys) == set(DEFAULT_ORDER)


def hidden_columns(saved: dict[str, bool]) -> set[str]:
    """The columns hidden: the default ones, as changed by what is saved."""
    hidden = set(DEFAULT_HIDDEN)
    for key, is_hidden in saved.items():
        if key not in BY_KEY:
            continue
        if is_hidden:
            hidden.add(key)
        else:
            hidden.discard(key)
    return hidden
