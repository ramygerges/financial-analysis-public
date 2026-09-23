-- A prompt for each question: the question put the way an AI model should be
-- asked it, kept to be copied into one and its answer weighed against your
-- own. "Return on capital employed, and its trend" is a question; "calculate
-- the average and median ROCE over the last 5 years, with and without cash,
-- leaving goodwill out unless acquisitions are habitual" is its prompt.
--
-- On the question rather than in a table of its own, because it goes wherever
-- the question goes: edited and removed with it, and copied with it when an
-- analysis is started. A new analysis therefore begins with the template's
-- prompts, and tailoring one for a company leaves the template and every other
-- analysis alone - the same independence as everything else in the copy.
-- Unlike an answer, a template question's prompt is saved.
--
-- NULL when there is none yet. TEXT holds the 10,000 characters the
-- application allows even when every one of them takes four bytes.

ALTER TABLE framework_questions
    ADD COLUMN prompt TEXT NULL AFTER text;
