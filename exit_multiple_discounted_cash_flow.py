# dog.py
from discounted_cash_flow import DiscountedCashFlow

class ExitMultipleDiscountedCashFlow(DiscountedCashFlow):

    def __init__(self, 
                 ticker, 
                 growth_rate, 
                 latest_annual_free_cash_flow,
                 years_projected,
                 shares_outstanding,
                 discount_rate,
                 cash_and_cash_equivalents,
                 liabilities,
                 average_price_to_free_cash_flow_ratio
                ):
        

        # Call the parent class's constructor to set the name
        super().__init__(ticker, growth_rate, latest_annual_free_cash_flow,years_projected,shares_outstanding,discount_rate,cash_and_cash_equivalents,liabilities)
        
        # Additional properties for Dog class
        self.average_price_to_free_cash_flow_ratio = average_price_to_free_cash_flow_ratio

    # Get the total discounted cash flow value of the stock, using the perpetuity method.
    def discounted_cash_flow_value(self):

        # Get the list of the future free cash flows for the next X years
        future_free_cash_flows = self.generate_future_free_cash_flows()

        # Calculate the terminal value of the future free cash flows
        terminal_value = self.terminal_value(future_free_cash_flows[-1])

        # Get the list of present value future free cash flows
        list_of_pv_ffcf = self.generate_present_value_future_free_cash_flows(future_free_cash_flows)

        # Get the present terminal value
        pv_terminal_value = self.get_future_value_as_present_value(terminal_value, self.years_projected + 1)


        return sum(list_of_pv_ffcf) + pv_terminal_value + self.cash_and_cash_equivalents - self.liabilities

    # Get the total discounted cash flow value per share of the stock, using the perpetuity method.
    # def discounted_cash_flow_value_per_share(self) -> float:
    #     return (self.discounted_cash_flow_value()/self.shares_outstanding)

    # Get the terminal value
    def terminal_value(self, latest_annual_free_cash_flow) -> int:
        return latest_annual_free_cash_flow * self.average_price_to_free_cash_flow_ratio