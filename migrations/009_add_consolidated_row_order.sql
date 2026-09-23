-- The order Consolidated Analysis shows its metrics in, as the rows were
-- dragged. One row per metric, by the name the table shows it under.
--
-- An order rather than a list of moves: the page posts every metric, top to
-- bottom, whenever one is dropped, and the table is rewritten to match. So
-- saving the same order twice changes nothing, and there is never a
-- half-applied move to reconcile.
--
-- Empty is the default order - the one the code lists them in. A metric the
-- code adds later, and so missing from here, is shown beside the metric it
-- follows by default rather than lost.

CREATE TABLE consolidated_row_order (
    metric VARCHAR(100) PRIMARY KEY,
    position INT NOT NULL
);
