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