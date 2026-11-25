# ADR 5: A model of COPY INTO load metadata

Status: accepted.

Context: stages and COPY INTO cannot run on DuckDB, and the reload failure (the same file loaded twice) needs a test.

Options: test the COPY SQL as text only (it proves nothing about reloads); use a paid emulator (needs an auth token and a license the project does not meet, see [spec.md](../spec.md)); model the documented rule in Python, read the files with DuckDB and keep a load history table.

Decision: the model. `fake_copy.py` keeps a load record per table, file name and checksum, applies a 64 day window with an injected clock, and has `force` and `load_uncertain`. All matched files load in one transaction. The `COPY INTO`, stage, file format and pipe statements are written as SQL files and checked as text. The rules are listed in [fake-limits.md](../fake-limits.md).

A file with new content under an old name is loaded again, because it has a new checksum. This rule is not verified on Snowflake (documentation: https://docs.snowflake.com/en/user-guide/data-load-considerations-load, URL answered HTTP 200 on 2026-11-25). Duplicates that this can cause are the job of the MERGE into `CORE` on the primary key (see [0006](0006-change-capture.md)).

Consequence: the model is our reading of the documentation and can differ from Snowflake. A passing test shows the model is consistent, not that Snowflake behaves this way. The proof script ([proof.md](../proof.md)) is the only check against a real account, and it was never run. The second layer, the MERGE into `CORE`, is built and run on DuckDB. Cost: O(H) to read the load history of one table, O(F log F) to list F staged files, and O(N) to read N rows.
