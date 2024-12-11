from dataclasses import dataclass
from datetime import datetime, timedelta
from financial_statement_row import FinancialStatementRow

@dataclass
class IncomeStatementRow(FinancialStatementRow):
    fiscal_date_ending: datetime
    revenue: float
    cost_of_revenue: float
    cost_of_goods_and_services_sold: float
    gross_profit: float
    operating_expenses: float
    operating_income: float
    ebit: float
    interest_income: float
    income_before_tax: float
    interest_expense: float
    income_tax_expense: float
    net_income: float
    diluted_shares_outstanding: int
    revenue_growth: float | None
    gross_profit_growth: float | None
    net_income_growth: float | None

    def get_revenue_formatted(self)->str:
        return self.format_big_number(self.revenue)

    def get_cost_of_revenue_formatted(self)->str:
        return self.format_big_number(self.cost_of_revenue)

    def get_cost_of_goods_and_services_sold_formatted(self)->str:
        return self.format_big_number(self.cost_of_goods_and_services_sold)

    def get_revenue_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.revenue_growth)

    def get_gross_profit_margin(self) -> float:
        return self.gross_profit/self.revenue

    def get_gross_profit_margin_formatted(self) -> str:
        return self.format_2d(self.get_gross_profit_margin())

    def get_gross_profit_formatted(self) -> str:
        return self.format_big_number(self.gross_profit)

    def get_gross_profit_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.gross_profit_growth)
    
    def get_operating_income_formatted(self)->str:
        return self.format_big_number(self.operating_income)
    
    def get_interest_expense_formatted(self)->str:
        return self.format_big_number(self.interest_expense)
    
    def get_operating_expenses_formatted(self)->str:
        return self.format_big_number(self.operating_expenses)
    
    def get_interest_income_formatted(self)->str:
        return self.format_big_number(self.interest_income)
    
    def get_interest_coverage_ratio_formatted(self)->str:
        interest_expense = self.interest_expense if self.interest_expense > 0 else 1
        return self.format_2d(self.ebit/interest_expense)

    def get_net_income_margin(self) -> float:
        return self.net_income/self.revenue

    def get_net_income_margin_formatted(self) -> str:
        return self.format_2d(self.get_net_income_margin())

    def get_net_income_formatted(self) -> str:
        return self.format_big_number(self.net_income)

    def get_diluted_shares_outstanding_formatted(self) -> str:
        return self.format_big_number(self.diluted_shares_outstanding)

    def get_net_income_yoy_growth(self) -> str:
        return self.format_growth_as_percentage(self.net_income_growth)

    def get_return_on_capital(self, invested_capital: float) -> float:
        return self.net_income/invested_capital

    def get_return_on_tangible_assets(self, assets_less_intangibles: float) -> float:
        return self.net_income/assets_less_intangibles

    def get_return_on_capital_employed(self, capital_employed: float) -> float:
        return self.operating_income/capital_employed

    def get_return_on_equity(self, shareholder_equity: float) -> float:
        return self.net_income/shareholder_equity

    def get_return_on_tangible_assets_formatted(self, assets_less_intangibles: float) -> str:
        return_on_tangible_assets = self.format_2d(self.get_return_on_tangible_assets(assets_less_intangibles)) if assets_less_intangibles > 0 else "N/A"
        return return_on_tangible_assets

    def get_return_on_capital_formatted(self, invested_capital: float) -> str:
        return self.format_2d(self.get_return_on_capital(invested_capital))

    def get_return_on_capital_employed_formatted(self, capital_employed: float) -> str:
        return self.format_2d(self.get_return_on_capital_employed(capital_employed))

    def get_return_on_equity_formatted(self, shareholder_equity: float) -> str:
        return self.format_2d(self.get_return_on_equity(shareholder_equity))

    def get_earnings_per_share(self, shares_outstanding: int) -> float:
        return self.net_income/shares_outstanding

    def get_earnings_per_share_formatted(self, shares_outstanding: int) -> str:
        return self.format_2d(self.get_earnings_per_share(shares_outstanding))

    def get_price_to_earnings(self, price: float, shares_outstanding: int) -> float:
        return price/self.get_earnings_per_share(shares_outstanding)

    def get_price_to_earnings_formatted(self, price: float, shares_outstanding: int) -> str:
        return self.format_2d(self.get_price_to_earnings(price, shares_outstanding))

    @staticmethod
    def createFromResponseData(
        fiscal_date_ending: datetime,
        exchange_rate: float,
        revenue: str,
        cost_of_revenue: str,
        cost_of_goods_and_services_sold: str,
        gross_profit: str,
        operating_expenses: str,
        operating_income: str,
        ebit: str,
        interest_income: str,
        interest_expense: str,
        income_before_tax: str,
        income_tax_expense: str,
        net_income: str,
        prev_revenue: float | None,
        prev_gross_profit: float | None,
        prev_net_income: float | None,
        diluted_shares_outstanding: str = None,
    ) -> 'IncomeStatementRow':

        # Convert all the numeric strings to floats, otherwise set them to 0.
        diluted_shares_outstanding = float(diluted_shares_outstanding) * exchange_rate if diluted_shares_outstanding is not None else 0
        net_income = float(net_income) * exchange_rate if net_income != "None" else 0.0
        income_tax_expense = float(income_tax_expense) * exchange_rate if income_tax_expense != "None" else 0.0
        income_before_tax = float(income_before_tax) * exchange_rate if income_before_tax != "None" else 0.0
        interest_expense = float(interest_expense) * exchange_rate if interest_expense != "None" else 0.0
        ebit = float(ebit) * exchange_rate if ebit != "None" else 0.0
        operating_income = float(operating_income) * exchange_rate if operating_income != "None" else 0.0
        operating_expenses = float(operating_expenses) * exchange_rate if operating_expenses != "None" else 0.0
        interest_income = float(interest_income) * exchange_rate if interest_income != "None" else 0.0
        gross_profit = float(gross_profit) * exchange_rate if gross_profit != "None" else 0.0

        # Default revenue to 1 since it is often the denominator when making calculations such as net income margin.
        cost_of_revenue = float(cost_of_revenue) * exchange_rate if cost_of_revenue != "None" else 1
        cost_of_goods_and_services_sold = float(cost_of_goods_and_services_sold) * exchange_rate if cost_of_goods_and_services_sold != "None" else 1
        revenue = float(revenue) * exchange_rate if revenue != "None" else 1

        # If the previous values for the financial metrics were provided, set the growth of each of them compared to the previous year.
        net_income_growth = FinancialStatementRow.calculate_growth_percentage(prev_net_income, net_income) if prev_net_income is not None else None
        gross_profit_growth = FinancialStatementRow.calculate_growth_percentage(prev_gross_profit, gross_profit) if prev_gross_profit is not None else None
        revenue_growth = FinancialStatementRow.calculate_growth_percentage(prev_revenue, revenue) if prev_revenue is not None else None

        # Return an income statement row.
        return IncomeStatementRow(
            fiscal_date_ending = fiscal_date_ending,
            revenue = revenue,
            cost_of_revenue = cost_of_revenue,
            cost_of_goods_and_services_sold = cost_of_goods_and_services_sold,
            gross_profit = gross_profit,
            operating_expenses = operating_expenses,
            operating_income = operating_income,
            ebit = ebit,
            interest_income = interest_income,
            interest_expense = interest_expense,
            income_before_tax = income_before_tax,
            income_tax_expense = income_tax_expense,
            net_income = net_income,
            diluted_shares_outstanding = diluted_shares_outstanding,
            revenue_growth = revenue_growth,
            gross_profit_growth = gross_profit_growth,
            net_income_growth = net_income_growth
        )
