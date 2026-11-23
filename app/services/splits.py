"""
Restating a filing's share counts and per-share figures for the splits that
came after it, so they meet today's prices on the same footing.

Yahoo restates every past close in today's shares: QNAP's stock dividend of two
shares per ten on 24 August 2026 is a 1.2:1 split to Yahoo, and its 31 December
2025 close of NT$760 comes back as 633.33. FMP and Yahoo restate their past
share counts and EPS the same way - NVDA's FY2024 diluted count is 24.9bn, after
the 10:1 split of June 2024 - so a past close times a past count is still the
market cap of the day, and a per-share value from a past year can be set beside
a past close or today's price (services/price_gap.py does both).

A filing states neither. It prints the shares that existed when it was written,
so QNAP's FY2025 figures rest on 33.1m shares where today there are 39.75m.
Read as they stand, that understated every earlier market cap by a sixth and
made the FY2025 limit prices a fifth too high against today's price. The
filing-based providers restate with what is here, which makes their figures
what FMP or Yahoo would have shown for the same company.

WHICH SPLITS: every one dated AFTER the cutoff, where the cutoff is the date the
figure's basis was fixed - and that differs by figure:

- A share count read off a BALANCE SHEET is the capital issued at the balance
  sheet date, never revised later. Its cutoff is that date.
- EPS, and the weighted count behind it, follow IAS 33.64: a split after the
  period end but before the statements are authorised for issue is already
  applied. Their cutoff is the AUTHORISATION date. Taiwan's stock dividends
  mostly go ex in July to September, the same weeks the half-year reports are
  approved, so this is not a corner case.

A split is dated by its ex-date, the first day the stock trades on the new
basis, so one dated ON the cutoff is already in the figure.

The restated figures change whenever a company splits again, as FMP's do: a
stored row is in the shares of the day it was fetched, and a re-fetch brings it
up to date.
"""

import math
from datetime import date as Date

# (ex-date, shares each old share became), oldest first - 1.2 for a stock
# dividend of two per ten, 0.1 for a one-for-ten consolidation.
Split = tuple[Date, float]


def factor_after(splits: tuple[Split, ...] | list[Split], cutoff: Date) -> float:
    """How many of today's shares one share at `cutoff` has become."""
    return math.prod(ratio for ex_date, ratio in splits if ex_date > cutoff)


def restate_count(count, splits, cutoff: Date) -> int | None:
    """A share count in today's shares. None stays None."""
    if count is None:
        return None
    return int(round(count * factor_after(splits, cutoff)))


def restate_per_share(value, splits, cutoff: Date) -> float | None:
    """A per-share figure in today's shares. None stays None."""
    if value is None:
        return None
    return value / factor_after(splits, cutoff)
