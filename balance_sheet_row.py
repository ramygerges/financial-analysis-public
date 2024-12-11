from dataclasses import dataclass
from datetime import datetime, timedelta
from financial_statement_row import FinancialStatementRow

@dataclass
class BalanceSheetRow(FinancialStatementRow):
    fiscal_date_ending: datetime
    common_stock_shares_outstanding: float
    assets: float
    liabilities: float
    current_assets: float
    inventory: float
    current_liabilities: float
    short_term_debt: float
    working_capital: float
    treasury_stock: float
    intangible_assets: float
    shareholder_equity: float
    long_term_debt: float
    cash_and_cash_equivalents_at_carrying_value: float
    common_stock_shares_outstanding_growth: float | None
    assets_growth: float | None
    liabilities_growth: float | None
    current_assets_growth: float | None
    current_liabilities_growth: float | None
    working_capital_growth: float | None
    long_term_debt_growth: float | None
    cash_and_cash_equivalents_at_carrying_value_growth: float | None

    def get_invested_capital(self) -> float:
        return self.liabilities + self.shareholder_equity

    def get_book_per_share(self, common_stock_shares_outstanding: int) -> float:
        return self.shareholder_equity/common_stock_shares_outstanding

    def get_debt_to_equity(self) -> float:
        return self.liabilities/self.shareholder_equity

    def get_debt_to_equity(self) -> float:
        return self.liabilities/self.shareholder_equity

    def get_wb_debt_to_equity(self) -> float:
        return (self.long_term_debt + self.short_term_debt)/self.shareholder_equity

    def get_wb_debt_to_equity_formatted(self) -> float:
        return self.format_2d(self.get_wb_debt_to_equity())

    def get_debt_to_equity_formatted(self) -> str:
        return self.format_2d(self.get_debt_to_equity())

    def get_book_per_share_formatted(self, common_stock_shares_outstanding: int) -> str:
        return self.format_2d(self.get_book_per_share(common_stock_shares_outstanding))

    def get_common_stock_shares_outstanding_formatted(self) -> str:
        return self.format_big_number(self.common_stock_shares_outstanding)

    def get_assets_formatted(self) -> str:
        return self.format_big_number(self.assets)

    def get_liabilities_formatted(self) -> str:
        return self.format_big_number(self.liabilities)

    def get_current_assets_formatted(self) -> str:
        return self.format_big_number(self.current_assets)

    def get_inventory_turnover_formatted(self, cost_of_revenue: float) -> str:
        return self.format_2d(cost_of_revenue/self.inventory) if self.inventory > 0 else 0.0

    def get_current_liabilities_formatted(self) -> str:
        return self.format_big_number(self.current_liabilities)

    def get_working_capital_formatted(self) -> str:
        return self.format_big_number(self.working_capital)

    def get_treasury_stock_formatted(self) -> str:
        return self.format_big_number(self.treasury_stock)

    def get_intangible_assets_formatted(self) -> str:
        return self.format_big_number(self.intangible_assets)

    def get_shareholder_equity_formatted(self) -> str:
        return self.format_big_number(self.shareholder_equity)

    def get_long_term_debt_formatted(self) -> str:
        return self.format_big_number(self.long_term_debt)

    def get_cash_and_cash_equivalents_at_carrying_value_formatted(self) -> str:
        return self.format_big_number(self.cash_and_cash_equivalents_at_carrying_value)

    def get_common_stock_shares_outstanding_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.common_stock_shares_outstanding_growth)

    def get_assets_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.assets_growth)

    def get_liabilities_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.liabilities_growth)

    def get_current_assets_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.current_assets_growth)

    def get_current_liabilities_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.current_liabilities_growth)

    def get_working_capital_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.working_capital_growth)

    def get_long_term_debt_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.long_term_debt_growth)

    def get_cash_and_cash_equivalents_at_carrying_value_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.cash_and_cash_equivalents_at_carrying_value_growth)

    def get_assets_less_intangibles(self) -> float:
        return self.assets - self.intangible_assets

    def get_assets_less_intangibles_formatted(self) -> str:
        return self.format_big_number(self.get_assets_less_intangibles())

    def get_assets_less_intangibles_to_liabilities(self) -> float:
        liabilities = self.liabilities if self.liabilities > 0 else 1
        return self.get_assets_less_intangibles()/liabilities

    def get_assets_less_intangibles_to_liabilities_formatted(self) -> str:
        return self.format_2d(self.get_assets_less_intangibles_to_liabilities())

    def get_current_ratio(self) -> float:
        return self.current_assets/self.current_liabilities

    def get_current_ratio_formatted(self) -> str:
        return self.format_2d(self.get_current_ratio())

    def get_assets_less_intangibles_and_liabilities(self) -> float:
        return self.get_assets_less_intangibles() - self.liabilities

    def get_assets_less_intangibles_and_liabilities_formatted(self) -> str:
        return self.format_big_number(self.get_assets_less_intangibles_and_liabilities())

    def get_price_to_book_per_share(self, price, common_stock_shares_outstanding: int) -> float:
        return price/self.get_book_per_share(common_stock_shares_outstanding)

    def get_price_to_book_per_share_formatted(self, price, common_stock_shares_outstanding: int) -> str:
        return self.format_2d(self.get_price_to_book_per_share(price, common_stock_shares_outstanding))

    @staticmethod
    def createFromResponseData(
        fiscal_date_ending: datetime,
        exchange_rate: float,
        common_stock_shares_outstanding: str,
        assets: str,
        liabilities: str,
        current_assets: str,
        inventory: str,
        current_liabilities: str,
        short_term_debt: str,
        treasury_stock: str,
        intangible_assets: str,
        shareholder_equity: str,
        long_term_debt: str,
        cash_and_cash_equivalents_at_carrying_value: str,
        prev_common_stock_shares_outstanding: int | None,
        prev_assets: float | None,
        prev_liabilities: float | None,
        prev_current_assets: float | None,
        prev_current_liabilities: float | None,
        prev_long_term_debt: float | None,
        prev_cash_and_cash_equivalents_at_carrying_value: float | None
    )->'BalanceSheetRow':

        # Convert all the numeric strings to floats, otherwise set them to 0.
        common_stock_shares_outstanding = int(common_stock_shares_outstanding) if common_stock_shares_outstanding != "None" else 1
        assets = float(assets) * exchange_rate if assets != "None" else 0
        liabilities = float(liabilities) * exchange_rate if liabilities != "None" else 0
        current_assets = float(current_assets) * exchange_rate if current_assets != "None" else 0
        inventory = float(inventory) * exchange_rate if inventory != "None" else 0
        current_liabilities = float(current_liabilities) * exchange_rate if current_liabilities != "None" else 1
        short_term_debt = float(short_term_debt) * exchange_rate if short_term_debt != "None" else 0
        working_capital = current_assets - current_liabilities
        prev_working_capital = prev_current_assets - prev_current_liabilities if prev_current_assets is not None and prev_current_liabilities is not None else 0
        treasury_stock = float(treasury_stock) * exchange_rate if treasury_stock != "None" else 0
        intangible_assets = float(intangible_assets) * exchange_rate if intangible_assets != "None" else 0
        shareholder_equity = float(shareholder_equity) * exchange_rate if shareholder_equity != "None" and shareholder_equity != "0" else 1
        long_term_debt = float(long_term_debt) * exchange_rate if long_term_debt != "None" else 0
        cash_and_cash_equivalents_at_carrying_value = float(cash_and_cash_equivalents_at_carrying_value) * exchange_rate if cash_and_cash_equivalents_at_carrying_value != "None" else 0

        # If the previous values for the financial metrics were provided, set the growth of each of them compared to the previous year.
        common_stock_shares_outstanding_growth = FinancialStatementRow.calculate_growth_percentage(prev_common_stock_shares_outstanding, common_stock_shares_outstanding) if prev_common_stock_shares_outstanding is not None else None
        assets_growth = FinancialStatementRow.calculate_growth_percentage(prev_assets, assets) if prev_assets is not None else None
        liabilities_growth = FinancialStatementRow.calculate_growth_percentage(prev_liabilities, liabilities) if prev_liabilities is not None else None
        current_assets_growth = FinancialStatementRow.calculate_growth_percentage(prev_current_assets, current_assets) if prev_current_assets is not None else None
        current_liabilities_growth = FinancialStatementRow.calculate_growth_percentage(prev_current_liabilities, current_liabilities) if prev_current_liabilities is not None else None
        working_capital_growth = FinancialStatementRow.calculate_growth_percentage(prev_working_capital, working_capital) if prev_working_capital is not None else None
        long_term_debt_growth = FinancialStatementRow.calculate_growth_percentage(prev_long_term_debt, long_term_debt) if prev_long_term_debt is not None else None
        cash_and_cash_equivalents_at_carrying_value_growth = FinancialStatementRow.calculate_growth_percentage(prev_cash_and_cash_equivalents_at_carrying_value, cash_and_cash_equivalents_at_carrying_value) if prev_cash_and_cash_equivalents_at_carrying_value is not None else None

        return BalanceSheetRow(
            fiscal_date_ending = fiscal_date_ending,
            common_stock_shares_outstanding = common_stock_shares_outstanding,
            assets = assets,
            liabilities = liabilities,
            current_assets = current_assets,
            inventory = inventory,
            current_liabilities = current_liabilities,
            short_term_debt = short_term_debt,
            working_capital = working_capital,
            treasury_stock = treasury_stock,
            intangible_assets = intangible_assets,
            shareholder_equity = shareholder_equity,
            long_term_debt = long_term_debt,
            cash_and_cash_equivalents_at_carrying_value = cash_and_cash_equivalents_at_carrying_value,
            common_stock_shares_outstanding_growth = common_stock_shares_outstanding_growth,
            assets_growth = assets_growth,
            liabilities_growth = liabilities_growth,
            current_assets_growth = current_assets_growth,
            current_liabilities_growth = current_liabilities_growth,
            working_capital_growth = working_capital_growth,
            long_term_debt_growth = long_term_debt_growth,
            cash_and_cash_equivalents_at_carrying_value_growth = cash_and_cash_equivalents_at_carrying_value_growth
        )
