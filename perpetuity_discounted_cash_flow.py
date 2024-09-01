# dog.py
from discounted_cash_flow import DiscountedCashFlow

class PerpetuityDiscountedCashFlow(DiscountedCashFlow):

    # Set the perpetual growth rate
    PERPETUAL_GROWTH_RATE = 2.5

    # Get the total discounted cash flow value of the stock, using the perpetuity method.
    def discounted_cash_flow_value(self):

        # Get the list of the future free cash flows for the next X years
        future_free_cash_flows = self.generate_future_free_cash_flows()

        # Get the last future free cash flow value
        latest_future_free_cash_flows = future_free_cash_flows[-1]

        # Calculate the terminal value of the future free cash flows
        perpetual_growth_rate = 0.025
        discount_rate = 0.1
        future_terminal_value = self.terminal_value(latest_future_free_cash_flows)

        # Initialize empty list of future free cash flows
        list_of_pv_ffcf = self.generate_present_value_future_free_cash_flows(future_free_cash_flows)

        # Get the present value of the future terminal value
        pv_terminal_value = self.get_future_value_as_present_value(future_terminal_value, self.years_projected+1)

        return sum(list_of_pv_ffcf) + pv_terminal_value

    # Get the total discounted cash flow value per share of the stock, using the perpetuity method.
    def discounted_cash_flow_value_per_share(self) -> float:
        return (self.discounted_cash_flow_value()/self.shares_outstanding)

    # Get the terminal 
    def terminal_value(self, latest_annual_free_cash_flow) -> int:
        return (latest_annual_free_cash_flow * (1 + self.PERPETUAL_GROWTH_RATE))/(self.discount_rate - self.PERPETUAL_GROWTH_RATE)