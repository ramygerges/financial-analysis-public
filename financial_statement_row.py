class FinancialStatementRow():

    @staticmethod
    def formatBigNumber(num)->str:
        # num = float(numeric_str)
        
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
    def calculate_growth_percentage(old_value, new_value) -> float:
        if old_value == 0:
            return 0.0
        growth_percentage = float((new_value - old_value) / old_value) * 100
        return growth_percentage

    @staticmethod
    def formatTwoDecimals(value: float) -> str:
        return f"{value:.2f}"

    @staticmethod
    def formatted_growth_percentage(old_value, new_value) -> str:
        return f"{FinancialStatementRow.calculate_growth_percentage(old_value, new_value):.2f}%"

    @staticmethod
    def format_growth_as_percentage(growth_value: float | None):
        return f"{growth_value:.2f}%" if growth_value is not None else "N/A"