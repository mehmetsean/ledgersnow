# Changelog

## Unreleased

- Scaffold: pinned stack, license fields, local check, workflow.
- Table and column names read from synthbiz at tag v0.3.0.
- SQL splitter and text checks, with structural rules for the statement kinds that sqlglot returns as generic commands.
- Rewrites that turn Snowflake DDL into DuckDB DDL, and a list of statement kinds that are skipped.
- Migration runner on DuckDB with a meta table and a refusal when an applied file changed.
- Migrations V001 (schemas and RAW landing tables) and V002 (CORE tables).
- Migrations V003 (stage and two named file formats) and V004 (a pipe definition, written and not run).
- Model of stages and COPY INTO with load metadata: 64 day window, force, uncertain files, one transaction per call, column checks for CSV and Parquet, and reload property tests.
- The `sql/load/copy_journal_lines.sql` COPY statements, checked as text.
