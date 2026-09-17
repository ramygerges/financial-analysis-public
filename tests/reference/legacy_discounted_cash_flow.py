"""
VERBATIM copy of the repo's original `discounted_cash_flow.py` (commit
725b34b). Reference implementation for tests/test_dcf_valuation.py only.
"""

from abc import ABC, abstractmethod

class DiscountedCashFlow(ABC):

    def __init__(self,
                 ticker,
                 growth_rate,
                 latest_annual_free_cash_flow,
                 years_projected,
                 shares_outstanding,
                 discount_rate,
                 cash_and_cash_equivalents,
                 liabilities
                ):

        self.ticker = ticker
        self.growth_rate = growth_rate
        self.latest_annual_free_cash_flow = latest_annual_free_cash_flow
        self.years_projected = years_projected
        self.shares_outstanding = shares_outstanding
        self.discount_rate = discount_rate
        self.cash_and_cash_equivalents = cash_and_cash_equivalents
        self.liabilities = liabilities

    @abstractmethod
    def discounted_cash_flow_value(self) -> float:
        pass

    @abstractmethod
    def terminal_value(last_value, perpetual_growth_rate, discount_rate) -> int:
        pass

    # Get the total discounted cash flow value per share of the stock
    def discounted_cash_flow_value_per_share(self) -> float:
        return (self.discounted_cash_flow_value()/self.shares_outstanding)

    # Method to generate the list of future free cash flows
    def generate_future_free_cash_flows(self):

        # Initialize the list of future free cash flows
        future_free_cash_flows = []

        # Set the last free cash flow to the latest annual free cash flow.
        last_free_cash_flow = self.latest_annual_free_cash_flow

        # Generate the list of future free cash flows
        for i in range(1, self.years_projected + 1):
            future_free_cash_flow = last_free_cash_flow * (1 + (self.growth_rate/100))
            future_free_cash_flows.append(future_free_cash_flow)
            last_free_cash_flow = future_free_cash_flow

        # Return the list of future free cash flows
        return future_free_cash_flows
    
    # Get the present value of a future projected value
    def get_future_value_as_present_value(self, future_value, year):
        return future_value/((1 + self.discount_rate) ** year)

    # Generate the list of present values of the future free cash flows
    def generate_present_value_future_free_cash_flows(self, future_free_cash_flows):

        # Initialize empty list of future free cash flows
        present_value_future_free_cash_flows = []

        # Iterate through the list of future free cash flows
        for i, future_free_cash_flow in enumerate(future_free_cash_flows, start=1):
            current_pv_ffcf = self.get_future_value_as_present_value(future_free_cash_flow, i)
            present_value_future_free_cash_flows.append(current_pv_ffcf)

        return present_value_future_free_cash_flows