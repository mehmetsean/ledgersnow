# ledgersnow

Status: nothing has run on Snowflake yet. This repo is an early build of a small Snowflake project for finance ledger data. No test and no workflow connects to a Snowflake account. Built so far: the scaffold, table and column names read from synthbiz, a splitter and text checks for Snowflake SQL, rewrites that turn Snowflake DDL into DuckDB DDL, a migration runner on DuckDB, four migrations (schemas with RAW landing tables, CORE tables, a stage with two file formats, and a pipe definition), and a model of stages and COPY INTO with load metadata. Streams, tasks, the dynamic table, Snowpark code, policies, roles, the release script, the benchmark, the demo and the proof script are planned and not built. The full plan is in [docs/spec.md](docs/spec.md).

Each feature is planned to carry one of three labels:

- Ran locally: the code ran on this machine, on DuckDB for SQL that DuckDB can run.
- Checked as text: a parser or a rule checker read the SQL and nothing executed it.
- Written, linted, not run yet: no local tool can run it.

[docs/fake-limits.md](docs/fake-limits.md) lists, for each feature, which label it gets and which statement kinds sqlglot cannot parse.

Not affiliated with Snowflake Inc.

## Check what exists today

1. Install: `make setup`
2. Run all checks: `make check`

`make check` runs ruff, `mypy --strict` on `src` and `tests`, a check for dash characters, the SQL text check on every file under `sql/`, and pytest with coverage (at least 90 percent, branch coverage on). `make setup` installs synthbiz from a pinned commit of the sibling repo (see [DATA.md](DATA.md)), so it needs read access to that repo. The private CI path relies on uv being preinstalled on the runner. The public CI job installs synthbiz from its git URL, so synthbiz must be public before this repo goes public. The test run generates a small synthbiz dataset, writes it as CSV and as Parquet (the Parquet files need pyarrow, a dev dependency), and compares the column names of both with `src/ledgersnow/schema.py`. It also loads every table through the COPY model and compares the row counts with the generated data.

The SQL files are in `sql/migrations/`. To apply them on DuckDB by hand:

```
.venv/bin/python -c "import duckdb; from pathlib import Path; from ledgersnow.migrate import apply, load_migrations; print(apply(duckdb.connect(), load_migrations(Path('sql/migrations'))))"
```

It prints `[1, 2, 3, 4]`.

## Limits

- DuckDB is not Snowflake. Types, functions, NULL and collation edge cases and identifier case rules can differ. The translation list covers only what the migrations use.
- A passing text check means a parser or a regex rule found no problem. It does not mean Snowflake accepts the statement.
- The rewrites drop `PRIMARY KEY` clauses, so DuckDB does not enforce those keys, as Snowflake does not. A duplicate key is not caught by the local tables.
- The migration runner works on DuckDB only. A runner for a real account is planned and not built.
- The COPY INTO model is our reading of the Snowflake documentation, run on DuckDB. It is not Snowflake. [docs/fake-limits.md](docs/fake-limits.md) lists each rule and what is not modeled.
- The stage, file formats and COPY statements are checked as text only. The pipe definition is written, linted, not run yet.
- The second layer of reload safety (a MERGE into `CORE`) is planned and not built, so a forced reload duplicates rows in `RAW`.
- The statement splitter handles single quotes with doubled or backslash escapes, double quotes, `$$` bodies and comments. A file that ends inside an open quote, `$$` body or comment gets a finding.
- All data is synthetic. See [DATA.md](DATA.md).

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.

## License

All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan

Outside code contributions are not accepted. Bug reports by issue are fine. Third-party parts keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
