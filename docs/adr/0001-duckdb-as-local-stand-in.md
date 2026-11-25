# ADR 1: DuckDB as the local stand-in for SQL

Status: accepted.

Context: the project has no Snowflake account in its tests or CI. A test still needs to run SQL.

Options: Snowpark local testing mode for everything (the Snowflake documentation says it does not support raw SQL through `session.sql`, so it cannot run migrations: https://docs.snowflake.com/en/developer-guide/snowpark/python/testing-locally, read 2026-11-25); a Snowflake emulator (the one considered needs an auth token, see [spec.md](../spec.md) and https://hub.docker.com/r/localstack/snowflake, read 2026-11-25); DuckDB for SQL, with Snowpark local testing only for the Snowpark code.

Decision: DuckDB 2.0.1 runs the SQL that it can run, after a small translation step (`dialect.py`). Statement kinds with no local equivalent are listed in `SKIPPED` with a reason and are checked as text only.

Consequence: every feature carries one of three labels: ran locally, checked as text, written and not run yet. The demo report shows them. DuckDB is not Snowflake, so a passing test says nothing about Snowflake behavior. [fake-limits.md](../fake-limits.md) lists what is not run.
