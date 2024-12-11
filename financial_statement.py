from datetime import datetime
import math
import pandas as pd
from pandas import Series
from dataclasses import dataclass
from financial_modeling_prep_api import FinancialModelingPrepAPI

@dataclass
class FinancialStatement():
    ticker: str
    financial_statement_rows: Series
    from_year: int
    until_year: int
    WANTED_CURRENCY = "USD"

    def get_property_values(self, property_name: str)->list:

        # Initialize an empty list for the property values.
        property_values = []

        # Loop through the list of financial statement rows to get the property's values.
        for date, financial_statement_row in self.financial_statement_rows.items():
            property_values.append(getattr(financial_statement_row, property_name, None))

        # Return the list of the property's values.
        return property_values

    def get_property_growth_rate(self, property_name: str)->list:

        # Get the list of the property values.
        property_values = self.get_property_values(property_name)

        # If the property has less than 2 values, raise an error.
        if len(property_values) < 2:
            raise ValueError(f"Property {property_name} needs at least 2 values for growth rate.")

        # Return the average growth rate of the supplied property.
        return FinancialStatement.get_average_growth_rate_from_values(property_values)

    @staticmethod
    def get_average_growth_rate_from_values(values: list):

        # Get the growth factors from the list.
        growth_factors = [(values[i+1] / values[i]) for i in range(len(values) - 1) if values[i] != 0]

        # Convert growth factors to growth rates (subtract 1 to get rate) and average them.
        growth_rates = [(factor - 1) for factor in growth_factors]
        average_growth_rate = sum(growth_rates) / len(growth_rates)

        # Return as a percentage.
        return (average_growth_rate * 100)

    def get_property_5y_growth_rate(self, property_name: str)->list:

        # Get the list of the property values.
        property_values = self.get_property_values(property_name)

        # If the property has at least 2 values, calculate the g
        if len(property_values) < 5:
            raise ValueError(f"Property {property_name} needs at least 5 values for the 5y growth rate.")

        # Return the average growth rate of the supplied property.
        return FinancialStatement.get_average_growth_rate_from_values(property_values[-5:])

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
    def getExchangeRate(from_currency: str, to_currency: str):
        exchange_rates = FinancialModelingPrepAPI.getExchangeRate(from_currency, to_currency)
        return exchange_rates['priceAvg200'][0]