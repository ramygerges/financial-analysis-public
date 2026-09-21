-- Business analyses: one per company, each its own copy of the analysis
-- framework, filled in - and reshaped, if need be - for that company alone.
--
-- A copy rather than a reference to the template. Starting an analysis copies
-- the template's sections, headings and questions as they stand, and from then
-- on the two are independent: rewording a question in one company's analysis
-- leaves the template and every other analysis alone, and changing the
-- template later does not rewrite analyses already under way.
--
-- The copies live in the framework's own tables. A section with no
-- `analysis_id` belongs to the template; one with an `analysis_id` belongs to
-- that analysis, and its headings and questions come with it. Removing an
-- analysis removes its sections, and they their headings and questions (every
-- foreign key cascades).
--
-- `answer` is the one thing a template question never has. The template's
-- answer boxes are not saved; an analysis's are.
--
-- One analysis per ticker, enforced by the unique key. A company that could
-- not be found has no ticker, only a name - NULL tickers do not collide - and
-- the application keeps those one per name.

CREATE TABLE analyses (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ticker VARCHAR(50),
    company_name VARCHAR(255) NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (ticker)
);

ALTER TABLE framework_sections
    ADD COLUMN analysis_id INT NULL AFTER id,
    ADD CONSTRAINT fk_framework_sections_analysis
        FOREIGN KEY (analysis_id) REFERENCES analyses(id) ON DELETE CASCADE;

ALTER TABLE framework_questions
    ADD COLUMN answer MEDIUMTEXT NULL AFTER text;
