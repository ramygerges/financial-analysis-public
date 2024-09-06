class DividendDiscountModel():

    def __init__(self, 
                 ticker,
                 dividend_growth_rate,
                 weighted_average_cost_capital,
                 last_year_dividend
                ):
        
        self.ticker = ticker
        self.dividend_growth_rate = dividend_growth_rate
        self.weighted_average_cost_capital = weighted_average_cost_capital
        self.last_year_dividend = last_year_dividend

    # Calculate the intrinsic value per share of the stock
    def value(self):
        next_year_dividend = self.last_year_dividend * (1 + self.dividend_growth_rate)
        return next_year_dividend / (self.weighted_average_cost_capital - self.dividend_growth_rate)