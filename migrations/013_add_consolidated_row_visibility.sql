-- Which of Consolidated Analysis' rows are hidden - listed under their view's
-- Hidden rows instead of in its table - or shown, where that differs from the
-- default. One row per metric, by the name the table shows it under.
--
-- Changes from the default rather than the whole list: the code says which
-- rows start hidden, so a metric it adds later, or one it starts hiding, takes
-- the code's word until it is hidden or shown here.

CREATE TABLE consolidated_row_visibility (
    metric VARCHAR(100) PRIMARY KEY,
    hidden BOOLEAN NOT NULL
);
