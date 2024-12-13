import pandas as pd
from dataclasses import dataclass, field
from financial_modeling_prep_api import FinancialModelingPrepAPI
from typing import Dict

@dataclass
class ExchangeRates():
    exchange_rates: Dict[str, int] = field(default_factory=dict)
    DEFAULT_WANTED_CURRENCY = "USD"

    def getExchangeRate(self, from_currency: str, to_currency: str):

        # Get the from_to_currency string as a concatenation of the from currency to the to currency (e.g. EURUSD).
        from_to_currency = f"{from_currency}{to_currency}"

        # If the exhange rate is not in our dictionary of exchange rates, add it.
        if from_to_currency not in self.exchange_rates:
            self.exchange_rates[from_to_currency] = ExchangeRates.get200ExchangeRate(from_currency, to_currency)

        # Return this class's exchange rate.
        return self.exchange_rates[from_to_currency]

    @staticmethod
    def get200ExchangeRate(from_currency: str, to_currency: str):
        exchange_rates = FinancialModelingPrepAPI.getExchangeRate(from_currency, to_currency)
        return exchange_rates['priceAvg200'][0]