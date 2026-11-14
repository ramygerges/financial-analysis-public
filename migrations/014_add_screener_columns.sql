-- The Company Screener's columns: the order they are dragged into, and which
-- are hidden - listed under Hidden columns below the results instead of in
-- the table. One row per column, by the key the code knows it under
-- (`market_cap`, `pe_ratio`, ...), in each table.
--
-- The order is saved whole, as with consolidated_row_order: the page posts
-- every column, left to right, whenever one is dropped. Empty is the default
-- order, and a column the code adds later, missing from here, is shown beside
-- the column it follows by default rather than lost.
--
-- Visibility is kept as changes from the default, as with
-- consolidated_row_visibility: a column the code adds later takes the code's
-- word until it is hidden or shown here.

CREATE TABLE screener_column_order (
    column_key VARCHAR(50) PRIMARY KEY,
    position INT NOT NULL
);

CREATE TABLE screener_column_visibility (
    column_key VARCHAR(50) PRIMARY KEY,
    hidden BOOLEAN NOT NULL
);
