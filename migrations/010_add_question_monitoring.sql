-- Questions to monitor: those of a business analysis's questions whose answer
-- is worth coming back to - a customer concentration that may ease, a margin
-- that may not hold - marked by the flag beside each one and listed together
-- on the analysis's own page, each a link to the question.
--
-- When it was marked rather than only whether, so the list can say how long
-- something has been watched. NULL while a question is not monitored.
--
-- Like an answer, only ever on an analysis's questions: the template's have
-- no company to monitor, and starting an analysis does not copy it.

ALTER TABLE framework_questions
    ADD COLUMN monitored_at DATETIME NULL AFTER answer;
