class GrahamValuation():

    PE_NO_GROWTH = 8.5
    REVISED_PE_NO_GROWTH = 7.0

    AVERAGE_YIELD_AAA_BOND = 4.4

    def __init__(self, 
                 ticker, 
                 earnings_per_share, 
                 growth_rate,
                 current_yield_aaa_bond,
                 shares_outstanding
                ):
        # The stock ticker, example TSLA for Tesla.
        self.ticker = ticker

        # The net income per share.
        self.earnings_per_share = earnings_per_share

        # The forecasted growth rate of the company.
        self.growth_rate = growth_rate

        # The current yield of a triple A bond.
        self.current_yield_aaa_bond = current_yield_aaa_bond

        # The number of outstanding common stock shares.
        self.shares_outstanding = shares_outstanding

    # 
    def value_per_share(self):
        return (self.earnings_per_share * (self.PE_NO_GROWTH + (2 * self.growth_rate)) * self.AVERAGE_YIELD_AAA_BOND) / self.current_yield_aaa_bond
    
    # Get the value per share after a margin of safety has been applied
    def value_per_share_after_margin(self, margin_of_safety) -> float:
        return self.value_per_share() * (1 - margin_of_safety)
    
    def revised_value_per_share(self):
        return (self.earnings_per_share * (self.REVISED_PE_NO_GROWTH + (self.growth_rate)) * self.AVERAGE_YIELD_AAA_BOND) / self.current_yield_aaa_bond
    
    # Get the value per share after a margin of safety has been applied
    def revised_value_per_share_after_margin(self, margin_of_safety) -> float:
        return self.revised_value_per_share() * (1 - margin_of_safety)