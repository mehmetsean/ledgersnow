-- streams

CREATE STREAM IF NOT EXISTS RAW.journal_lines_stream
    ON TABLE RAW.journal_lines
    APPEND_ONLY = TRUE;

CREATE STREAM IF NOT EXISTS CORE.journal_lines_stream
    ON TABLE CORE.journal_lines;
