from dataclasses import dataclass

@dataclass
class DividendDiscountModel():
    ticker: str
    dividend_growth_rate: float
    wacc: float
    last_year_dividend: float

    # Calculate the intrinsic value per share of the stock
    def value(self):
        next_year_dividend = self.last_year_dividend * (1 + self.dividend_growth_rate)
        return next_year_dividend / ((self.wacc - self.dividend_growth_rate)/100)
    