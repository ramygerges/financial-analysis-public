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

        # Calculating the average growth rate if growth rates were found.
        average_growth_rate = sum(growth_rates) / len(growth_rates) if len(growth_rates) > 0 else 0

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
