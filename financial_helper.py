import pandas as pd
from datetime import datetime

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
    def getUnlessNone(value):
        return value if value is not None else "N/A"

    # def get_nearest_business_day(date: datetime) -> pd.Timestamp:

    #     # Check if the provided date is a business day
    #     if pd.bdate_range(start=date, end=date).empty:
    #         # If it's not a business day, find the nearest one
    #         return pd.Timestamp(date) + pd.offsets.BDay()
    #     else:
    #         # If it's already a business day, return it
    #         return pd.Timestamp(date)

    def get_nearest_business_day(date: datetime) -> pd.Timestamp:
        # If the provided date is a weekend (Saturday or Sunday)
        if date.weekday() == 5 or date.weekday() == 6:  # Saturday
            return pd.Timestamp(date) - pd.offsets.BDay()
        # elif date.weekday() == 6:  # Sunday
        #     return pd.Timestamp(date) + pd.offsets.BDay()
        else:
            return pd.Timestamp(date)