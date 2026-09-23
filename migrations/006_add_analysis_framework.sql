-- The analysis framework, stored so it can be edited from the Analyses pages.
--
-- It began as a Python list, which made every reworded question a code change.
-- It is data now: the sections every business is put through, the headings
-- within each section, and the questions under each heading. Three tables
-- rather than one because each level is edited on its own - a section renamed,
-- a heading added to a section, a question removed from a heading.
--
-- Removing a heading takes its questions with it (the foreign key cascades).
-- Sections are renamed and described from the pages but not removed, so
-- nothing there ever cascades in practice; the key is declared anyway.
--
-- `position` orders siblings and is never renumbered. Something new goes after
-- the last, and a removed row leaves a gap the ordering does not notice.
--
-- The INSERTs are the framework as it stood when this was written, so the step
-- that creates the tables also leaves a working framework in them. From then
-- on the database is the only copy. They must stay free of semicolons, double
-- hyphens and percent signs: the runner splits on the first two and hands the
-- statement to a driver that reads the third as a format placeholder.

CREATE TABLE framework_sections (
    id INT AUTO_INCREMENT PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    description TEXT,
    position INT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE framework_headings (
    id INT AUTO_INCREMENT PRIMARY KEY,
    section_id INT NOT NULL,
    title VARCHAR(255) NOT NULL,
    position INT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_framework_headings_section
        FOREIGN KEY (section_id) REFERENCES framework_sections(id) ON DELETE CASCADE,
    INDEX (section_id)
);

CREATE TABLE framework_questions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    heading_id INT NOT NULL,
    text TEXT NOT NULL,
    position INT NOT NULL,
    created TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_framework_questions_heading
        FOREIGN KEY (heading_id) REFERENCES framework_headings(id) ON DELETE CASCADE,
    INDEX (heading_id)
);

INSERT INTO framework_sections (id, title, description, position) VALUES
    (1, 'Business Economics', 'What the business earns on the capital it uses, and how dependably it turns profit into cash.', 1),
    (2, 'Management', 'Who runs the business, how they allocate its capital, and whether their interests line up with shareholders''.', 2),
    (3, 'Products/Services', 'What the business sells, who buys it, and why they choose it.', 3),
    (4, 'Competitive Advantages', 'What protects the business''s returns from competitors, and whether that protection is growing or shrinking.', 4),
    (5, 'Business Model', 'How the business makes money: what it charges for, what it costs to deliver, and when the cash arrives.', 5),
    (6, 'Growth Runway', 'How far the business can grow from here, what that growth will need, and what could stop it.', 6);

INSERT INTO framework_headings (id, section_id, title, position) VALUES
    (1, 1, 'Financial Information', 1),
    (2, 1, 'Returns on Capital', 2),
    (3, 1, 'Resilience', 3),
    (4, 2, 'Leadership', 1),
    (5, 2, 'Capital Allocation', 2),
    (6, 2, 'Alignment', 3),
    (7, 3, 'Offering', 1),
    (8, 3, 'Customers', 2),
    (9, 3, 'Risks', 3),
    (10, 4, 'Industry', 1),
    (11, 4, 'Moat', 2),
    (12, 4, 'Durability', 3),
    (13, 5, 'Revenue Model', 1),
    (14, 5, 'Cost Structure', 2),
    (15, 5, 'Cash Cycle', 3),
    (16, 6, 'Market', 1),
    (17, 6, 'Growth Levers', 2),
    (18, 6, 'Outlook', 3);

INSERT INTO framework_questions (heading_id, text, position) VALUES
    (1, 'Revenue (latest fiscal year)', 1),
    (1, 'Operating margin', 2),
    (1, 'Free cash flow (latest fiscal year)', 3),
    (1, 'Net cash or net debt', 4),
    (2, 'Return on capital employed, and its trend over the last 10 years', 1),
    (2, 'How much capital does the business need to operate, and to grow?', 2),
    (2, 'Split capital expenditure into maintenance and growth', 3),
    (2, 'Owner earnings, and how they compare with reported net income', 4),
    (3, 'How did revenue and margins hold up in the last downturn?', 1),
    (3, 'How cyclical is demand?', 2),
    (3, 'What are the largest costs, and how much control does the business have over them?', 3),
    (4, 'Who are the CEO and CFO, and how long have they held their roles?', 1),
    (4, 'Is the business founder-led or family-controlled?', 2),
    (4, 'Have they delivered on what they said they would do?', 3),
    (5, 'How has cash been used over the last 10 years: reinvestment, acquisitions, dividends, buybacks, debt repayment?', 1),
    (5, 'Have acquisitions earned back what was paid for them?', 2),
    (5, 'Is the share count rising or falling?', 3),
    (6, 'What share of the company do insiders own?', 1),
    (6, 'How is management paid, and which measures drive the bonus?', 2),
    (6, 'Do the shareholder letters discuss mistakes candidly?', 3),
    (7, 'Describe the main products or services', 1),
    (7, 'Revenue by segment and by geography', 2),
    (7, 'Is the product a necessity or discretionary?', 3),
    (8, 'Who are the customers?', 1),
    (8, 'How concentrated is revenue? (share from the top 10 customers)', 2),
    (8, 'Why do customers choose this over the alternatives?', 3),
    (9, 'What would customers do if the product disappeared tomorrow?', 1),
    (9, 'What could make the product obsolete, or easy to substitute?', 2),
    (10, 'List the main competitors and the market share of each', 1),
    (10, 'Is competition rational, or prone to price wars?', 2),
    (10, 'How much bargaining power do suppliers and customers have?', 3),
    (11, 'Which advantages apply - brand, network effects, switching costs, cost advantage, scale, patents or licences - and what is the evidence for each?', 1),
    (11, 'Could a well-funded competitor replicate the business? What would it take?', 2),
    (11, 'When were prices last raised, and what happened to volumes?', 3),
    (12, 'Is the advantage widening or narrowing?', 1),
    (12, 'What could erode it over the next 10 years?', 2),
    (13, 'How does the business get paid: one-off sales, subscriptions, transaction fees, licensing?', 1),
    (13, 'What share of revenue is recurring?', 2),
    (13, 'Who pays, and who uses the product, if they are different?', 3),
    (14, 'Which costs are fixed, and which vary with sales?', 1),
    (14, 'How much of each extra dollar of revenue reaches operating profit?', 2),
    (15, 'Do customers pay upfront or on credit?', 1),
    (15, 'How much inventory and working capital does the business need?', 2),
    (15, 'How does working capital change as the business grows?', 3),
    (16, 'How large is the addressable market, and what share does the business hold?', 1),
    (16, 'How fast is the market growing?', 2),
    (17, 'Where will growth come from: volume, price, new products, new markets, acquisitions?', 1),
    (17, 'How much capital will growth need, and what return will it earn?', 2),
    (17, 'How long can the business keep reinvesting at high returns?', 3),
    (18, 'Realistic revenue and earnings growth over the next 5-10 years', 1),
    (18, 'What has to go right, and what could cap growth?', 2);
