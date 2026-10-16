-- The verdict on a business analysis: where a company ended up once it had
-- been put through the framework.
--
-- Three outcomes, and they are the whole of it. Two are rejections - the red
-- flags that make a business too risky, and the parameters it does not pass -
-- and the third is a business worth owning, which gets a thesis written for
-- it. NULL while nothing has been decided, which is every analysis under way.
--
-- `reason` is why it was rejected, and `thesis_summary` and `thesis` are the
-- case for owning it: the one line the Analyses list shows, and the case in
-- full. All three are kept when the verdict changes, so a business rejected
-- after a thesis was written - or accepted after being put aside - loses
-- nothing, and the page shows whichever belongs to the verdict it now has.
--
-- `buy_below` is the price worth paying. It is what separates the two halves
-- of a thesis the framework asks for - a business already at a price to invest
-- in, or one to wait on - and that is worked out at render rather than stored:
-- the last close decides it, and it moves every day. In the MAJOR unit of the
-- currency the stock TRADES in, which is the currency its price box shows:
-- pounds for a London listing, never the pence Yahoo quotes it in.
--
-- `decided_at` is when the verdict was last set, so the page can say since
-- when - like a question's monitored_at (migrations/010). NULL with no verdict.

ALTER TABLE analyses
    ADD COLUMN verdict VARCHAR(20) NULL AFTER company_name,
    ADD COLUMN decided_at DATETIME NULL AFTER verdict,
    ADD COLUMN reason MEDIUMTEXT NULL AFTER decided_at,
    ADD COLUMN thesis_summary VARCHAR(500) NULL AFTER reason,
    ADD COLUMN thesis MEDIUMTEXT NULL AFTER thesis_summary,
    ADD COLUMN buy_below DECIMAL(20,6) NULL AFTER thesis;
