from datetime import datetime
import math
import pandas as pd

class FinancialHelper:

    @staticmethod
    def format_big_number(numeric_str):
        num = float(numeric_str)
        
        # Check if the number is in billions
        if abs(num) >= 1_000_000_000:
            formatted = f"{num / 1_000_000_000:.2f}B"
        # Check if the number is in millions
        elif abs(num) >= 1_000_000:
            formatted = f"{num / 1_000_000:.2f}M"
        # Handle smaller numbers
        else:
            formatted = f"{num:.2f}"

        return formatted

    @staticmethod
    def calculate_growth_percentage(old_value, new_value):
        if old_value == 0:
            return 0
        growth_percentage = ((new_value - old_value) / old_value) * 100
        return growth_percentage

    @staticmethod
    def formatted_growth_percentage(old_value, new_value):
        return f"{FinancialHelper.calculate_growth_percentage(old_value, new_value):.2f}%"

    @staticmethod
    def geometric_mean_growth_rate(growth_rates_as_percent):

        # Step 1: Convert each percentage growth rate to its decimal form
        decimal_growth_factors = [(1 + r / 100) for r in growth_rates_as_percent]
        
        # Step 2: Multiply all the growth factors together
        product_of_factors = math.prod(decimal_growth_factors)
        
        # Step 3: Take the n-th root (n = number of years/growth rates)
        n = len(growth_rates_as_percent)
        geometric_mean_growth_factor = product_of_factors ** (1 / n)
        
        # Step 4: Convert back to percentage form
        average_growth_rate = (geometric_mean_growth_factor - 1) * 100
        
        return average_growth_rate

    @staticmethod
    def get_cost_of_debt_after_taxes(
        interest_expense_non_operating: float,
        total_debt: float,
        income_tax_expense: float,
        income_before_tax: float
    ):
        cost_of_debt_before_tax = interest_expense_non_operating / total_debt
        effective_tax_rate = income_tax_expense / income_before_tax

        # Return the cost of debt after tax.
        return cost_of_debt_before_tax * (1 - effective_tax_rate)

    @staticmethod
    def get_cost_of_equity(
        beta: float,
        expected_market_return: float,
        risk_free_rate: float, # treasury bond rates - yield for 10 years from yahoo finance.
    ):
        print(f"beta {beta}")
        print(f"expected_market_return {expected_market_return}")
        print(f"risk_free_rate {risk_free_rate}")
        market_return_less_risk_free_rate = expected_market_return - risk_free_rate
        print(f"market_return_less_risk_free_rate {market_return_less_risk_free_rate}")
        return risk_free_rate + (beta * market_return_less_risk_free_rate)

    @staticmethod
    def calculate_wacc(
        interest_expense_non_operating: float,
        total_debt: float, # liabilities from balance sheet,
        income_tax_expense: float,
        income_before_tax: float,
        beta: float, # 5y beta of said stock.
        expected_market_return: float, # 0.08 or 0.09.
        risk_free_rate: float, # treasury bond rates - yield for 10 years from yahoo finance.
        market_cap: float
    ) -> float:

        # Get the cost of debt and cost of equity.
        cost_of_debt_after_taxes = FinancialHelper.get_cost_of_debt_after_taxes(
            interest_expense_non_operating,
            total_debt,
            income_tax_expense,
            income_before_tax
        )

        # print(f"Cost of debt after taxes: {cost_of_debt_after_taxes}")

        # Calculate the weight of equity and debt.
        total_debt_and_equity = total_debt + market_cap
        debt_weight = total_debt / total_debt_and_equity
        market_cap_weight = market_cap / total_debt_and_equity

        # print(f"Weight of debt: {debt_weight}")
        # print(f"Weight of equity: {market_cap_weight}")

        cost_of_equity = FinancialHelper.get_cost_of_equity(beta, expected_market_return, risk_free_rate)

        # print(f"Cost of equity: {cost_of_equity}")

        # Return the weighted average cost of capital.
        return (cost_of_debt_after_taxes * debt_weight) + (cost_of_equity * market_cap_weight)


