-- The thesis explained like you are five, in place of the thesis in one line.
--
-- One line was too tight a box for the case put simply: it was cut at 500
-- characters, and every line break typed into it was run into one space. The
-- ELI5 thesis is written in the same box as the thesis in full - Markdown,
-- line breaks kept - and held to the same bound, which is the writer's to keep
-- short rather than the column's.
--
-- A rename rather than a new column, so the line already written for a
-- business becomes the start of its ELI5 thesis instead of being lost.

ALTER TABLE analyses
    CHANGE COLUMN thesis_summary thesis_eli5 MEDIUMTEXT NULL;
