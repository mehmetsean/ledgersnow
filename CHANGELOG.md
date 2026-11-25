# Changelog

## Unreleased

- Scaffold: pinned stack, license fields, local check, workflow.
- Table and column names read from synthbiz at tag v0.3.0.
- SQL splitter and text checks, with structural rules for the statement kinds that sqlglot returns as generic commands.
- Rewrites that turn Snowflake DDL into DuckDB DDL, and a list of statement kinds that are skipped.
- Migration runner on DuckDB with a meta table and a refusal when an applied file changed.
- Migrations V001 (schemas and RAW landing tables) and V002 (CORE tables).
