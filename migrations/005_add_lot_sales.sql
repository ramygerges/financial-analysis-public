-- Selling. Until now a lot could only be deleted, which lost the fact that it
-- ever existed - and with it the realised gain and the dividends it earned
-- before it was sold.
--
-- KEYED TO A SPECIFIC LOT, not to the ticker. The alternative is to record
-- transactions and re-derive which lots they came from, which means picking
-- FIFO or LIFO or average cost and hoping it matches what the broker actually
-- did. It usually will not. The broker performs the lot matching at the moment
-- of sale; this records its answer rather than guessing at it.
--
-- A lot is never shortened in place: `portfolio_holdings.shares` stays the
-- number ACQUIRED, and what remains is that minus the sales below. That is what
-- lets a dividend be credited against the share count held on ITS ex-date
-- rather than against whatever is left today.
--
-- `usd_rate` is the rate on the sale date, matching the purchase-date rate on
-- the lot: proceeds are converted at what they were worth when received, cost
-- at what it was worth when paid.
--
-- No commissions column. They are small enough not to be worth entering, and
-- adding one later is an ALTER plus a form field - the realised-gain
-- calculation subtracts fees as a single term, so nothing else moves.

CREATE TABLE portfolio_sales (
    id INT AUTO_INCREMENT PRIMARY KEY,
    holding_id INT NOT NULL,
    sold_on DATE NOT NULL,
    shares DECIMAL(20,6) NOT NULL,
    price DECIMAL(20,6) NOT NULL,
    usd_rate DECIMAL(20,10),
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_portfolio_sales_holding
        FOREIGN KEY (holding_id) REFERENCES portfolio_holdings(id) ON DELETE CASCADE,
    INDEX (holding_id)
);
