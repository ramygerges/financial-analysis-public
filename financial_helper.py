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