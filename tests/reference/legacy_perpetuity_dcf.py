"""
VERBATIM copy of the repo's original `perpetuity_discounted_cash_flow.py`
(commit 725b34b), with only its import path adjusted. Reference implementation
for tests/test_dcf_valuation.py, proving app/services/dcf_valuation.py returns
identical numbers. Not imported by the application.
"""

from tests.reference.legacy_discounted_cash_flow import DiscountedCashFlow

class PerpetuityDiscountedCashFlow(DiscountedCashFlow):

    # Set the perpetual growth rate
    PERPETUAL_GROWTH_RATE = 0.025

    # Get the total discounted cash flow value of the stock, using the perpetuity method.
    def discounted_cash_flow_value(self):

        # Get the list of the future free cash flows for the next X years
        future_free_cash_flows = self.generate_future_free_cash_flows()

        # Calculate the terminal value of the future free cash flows
        future_terminal_value = self.terminal_value(future_free_cash_flows[-1])

        # Initialize empty list of future free cash flows
        list_of_pv_ffcf = self.generate_present_value_future_free_cash_flows(future_free_cash_flows)

        # Get the present value of the future terminal value
        pv_terminal_value = self.get_future_value_as_present_value(future_terminal_value, self.years_projected+1)

        return sum(list_of_pv_ffcf) + pv_terminal_value + self.cash_and_cash_equivalents - self.liabilities

    # Get the total discounted cash flow value of the stock, using the perpetuity method.
    def discounted_cash_flow_less_liabilities_value(self):

        # Get the list of the future free cash flows for the next X years
        future_free_cash_flows = self.generate_future_free_cash_flows()

        # Calculate the terminal value of the future free cash flows
        future_terminal_value = self.terminal_value(future_free_cash_flows[-1])

        # Initialize empty list of future free cash flows
        list_of_pv_ffcf = self.generate_present_value_future_free_cash_flows(future_free_cash_flows)

        # Get the present value of the future terminal value
        pv_terminal_value = self.get_future_value_as_present_value(future_terminal_value, self.years_projected+1)

        return sum(list_of_pv_ffcf) + pv_terminal_value + self.cash_and_cash_equivalents

        # Get the total discounted cash flow value per share of the stock
    def discounted_cash_flow_less_liabilities_value_per_share(self) -> float:
        return (self.discounted_cash_flow_less_liabilities_value()/self.shares_outstanding)

    # Get the terminal 
    def terminal_value(self, latest_annual_free_cash_flow) -> int:
        return (latest_annual_free_cash_flow * (1 + self.PERPETUAL_GROWTH_RATE))/(self.discount_rate - self.PERPETUAL_GROWTH_RATE)