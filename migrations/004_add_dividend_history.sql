-- The full dividend history per ticker, not just a trailing total.
--
-- `portfolio_quotes.dividend_ttm` answers "what does this pay in a year". It
-- cannot answer "what has this paid ME", which needs every individual payment
-- and its date, so each lot can be credited only with the dividends that went
-- ex AFTER it was bought.
--
-- `usd_rate` is the rate on the ex-date, stored alongside the payment for the
-- same reason `portfolio_holdings.purchase_usd_rate` exists: a dividend paid in
-- 2023 was worth 2023 dollars, and converting the lot at one rate while
-- converting its income at another would make the total gain a mixture of two
-- different questions. Fetching it is nearly free - the FX series is downloaded
-- once per currency and every date is then an in-memory lookup.
--
-- Keyed on (ticker, ex_date): one payment per security per day, replaced
-- wholesale on each refresh so a restated amount corrects itself.

CREATE TABLE portfolio_dividends (
    ticker VARCHAR(50) NOT NULL,
    ex_date DATE NOT NULL,
    amount DECIMAL(20,6) NOT NULL,
    usd_rate DECIMAL(20,10),
    PRIMARY KEY (ticker, ex_date)
);
