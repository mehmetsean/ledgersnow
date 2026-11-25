# ledgersnow

Status: nothing has run on Snowflake yet. This repo is an early build of a small Snowflake project for finance ledger data. No test and no workflow connects to a Snowflake account. Built so far: the scaffold, table and column names read from synthbiz, a splitter and text checks for Snowflake SQL, rewrites that turn Snowflake DDL into DuckDB DDL, a migration runner on DuckDB, eleven migrations (schemas with RAW landing tables, CORE tables, a stage with two file formats, a pipe definition, two streams, a star schema as views, a dynamic table, a task graph, a result table, a JSON copy of the chart of accounts and a role to source type map), a model of stages and COPY INTO with load metadata, a model of streams, a MERGE into `CORE` that keeps the newest row per `line_id`, a trial balance, a benchmark of a full rebuild against the incremental merge, one Snowpark Python stored procedure and one Snowpark Python function (run only in Snowpark local testing mode), and a JSON copy of the chart of accounts read with `VARIANT`, `PARSE_JSON` and `LATERAL FLATTEN` (run only on DuckDB). The streams, the tasks and the dynamic table are checked as text and modeled on DuckDB, not run. Security as code is built: roles, grants, one masking policy and one row access policy as SQL files, a grant model with least privilege rules, and the policy bodies run on DuckDB as macros under a settable set of session roles. Attaching the policies, enforcement, `IS_ROLE_IN_SESSION` and the role hierarchy were not run on Snowflake. Cost and safe releases are built as text: a resource monitor and a small warehouse with `AUTO_SUSPEND = 60` and `AUTO_RESUME` in `sql/ops/`, an optional clustering key, `release.py` (statements for a clone, optionally as of some seconds ago, and for a database swap) and `credits.toml` with a helper that turns warehouse seconds into credits. None of it ran on Snowflake. The ops queries, the demo and the proof script are planned and not built. The full plan is in [docs/spec.md](docs/spec.md).

Each feature is planned to carry one of three labels:

- Ran locally: the code ran on this machine, on DuckDB for SQL that DuckDB can run.
- Checked as text: a parser or a rule checker read the SQL and nothing executed it.
- Written, linted, not run yet: no local tool can run it.

[docs/fake-limits.md](docs/fake-limits.md) lists, for each feature, which label it gets and which statement kinds sqlglot cannot parse.

Not affiliated with Snowflake Inc.

## Check what exists today

1. Install: `make setup`
2. Run all checks: `make check`

`make check` runs ruff, `mypy --strict` on `src`, `tests` and `benchmarks`, a check for dash characters, the SQL text check on every file under `sql/`, `scripts/reproduce_readme.py --check` (it recomputes the row ratios and the migration list that this README and docs/benchmark.md show), and pytest with coverage (at least 90 percent, branch coverage on). `make setup` installs synthbiz from a pinned commit of the sibling repo (see [DATA.md](DATA.md)), so it needs read access to that repo. The private CI path relies on uv being preinstalled on the runner. The public CI job installs synthbiz from its git URL, so synthbiz must be public before this repo goes public. The dev extra installs `snowflake-snowpark-python[localtest]`, and the Snowpark tests skip with a message if it is missing, and fail instead when the environment variable `CI` is set, so a CI run cannot pass without them. The test run generates a small synthbiz dataset, writes it as CSV and as Parquet (the Parquet files need pyarrow, a dev dependency), and compares the column names of both with `src/ledgersnow/schema.py`. It also loads every table through the COPY model and compares the row counts with the generated data.

The SQL files are in `sql/migrations/`. To apply them on DuckDB by hand:

```
.venv/bin/python -c "import duckdb; from pathlib import Path; from ledgersnow.migrate import apply, load_migrations; print(apply(duckdb.connect(), load_migrations(Path('sql/migrations'))))"
```

It prints `[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]`.

To run the Snowpark and JSON tests (local testing mode and DuckDB, not Snowflake):

```
.venv/bin/pytest tests/test_snowpark.py tests/test_snowpark_sql.py tests/test_semi.py --no-cov
```

To run the security tests (policy bodies as DuckDB macros, grant model; nothing here touches Snowflake):

```
.venv/bin/pytest tests/test_policy.py tests/test_grants.py --no-cov
```

To run the cost and release tests (text and arithmetic only; nothing here touches Snowflake):

```
.venv/bin/pytest tests/test_release.py tests/test_credits.py tests/test_ops_sql.py --no-cov
```

The settings and the credit rates are explained in [docs/cost.md](docs/cost.md). The clustering key file is optional and makes no speed claim: the documentation describes clustering for tables of multiple terabytes, and this data is far smaller.

To run the benchmark (DuckDB on this machine, not Snowflake):

```
.venv/bin/python benchmarks/run.py --sizes medium --months 12
```

It compares both final tables first and prints the timings only if they match. For the medium set with 12 months (command above) the full rebuild had 10.7 times as many input rows as the incremental merge (DuckDB, this machine). Rows are derived from table sizes, and `make check` recomputes this ratio. Timings vary from run to run: in [docs/benchmark.md](docs/benchmark.md) the full rebuild took between 1.0 and 3.3 times as long as the incremental path across six sets, and the ratio was larger for the larger sets. Treat the time ratio as a rough range.

## Limits

- DuckDB is not Snowflake. Types, functions, NULL and collation edge cases and identifier case rules can differ. The translation list covers only what the migrations use.
- A passing text check means a parser or a regex rule found no problem. It does not mean Snowflake accepts the statement.
- The rewrites drop `PRIMARY KEY` clauses, so DuckDB does not enforce those keys, as Snowflake does not. A duplicate key is not caught by the local tables.
- The Snowpark procedure and function ran only in Snowpark local testing mode. They were never registered or called on Snowflake, and `sql/snowpark/register.sql` is checked as text only. Local testing mode returns sums as floating point numbers, so very large sums are not exact in that mode.
- The `localtest` extra installs pandas and numpy, which this repo does not pin, so those versions can change between installs.
- The JSON copy ran on DuckDB `JSON` after rewrites in `dialect.py`. How Snowflake stores or flattens a `VARIANT` column was not run.
- The migration runner works on DuckDB only. A runner for a real account is planned and not built.
- The COPY INTO model is our reading of the Snowflake documentation, run on DuckDB. It is not Snowflake. [docs/fake-limits.md](docs/fake-limits.md) lists each rule and what is not modeled.
- The stage, file formats and COPY statements are checked as text only. The pipe definition is written, linted, not run yet.
- A forced reload duplicates rows in `RAW`. The MERGE into `CORE` on the primary key is the second layer, and a test shows that `CORE` stays the same.
- The stream model and the task graph check are our reading of the documentation. The root and child tasks, the streams and the dynamic table were never created on Snowflake, and whether the dynamic table can refresh incrementally is unknown.
- The statement splitter handles single quotes with doubled or backslash escapes, double quotes, `$$` bodies and comments. A file that ends inside an open quote, `$$` body or comment gets a finding.
- The policy bodies ran on DuckDB as macros. `IS_ROLE_IN_SESSION` there only checks the roles set by `with_session_roles`, and it does not follow the role hierarchy as Snowflake does. Creating roles, grants, attaching the policies and enforcement were not run on Snowflake. The roles and grants are checked as text and by a grant model that applies the rules in [docs/adr/0008-security-as-code.md](docs/adr/0008-security-as-code.md).
- The security files use the database name `LEDGERSNOW_DEV` and the warehouse name `LEDGER_WH`. `sql/ops/warehouse.sql` creates the warehouse (written, not run).
- The resource monitor, the warehouse, the clone and swap statements and the policy reference read are text that was checked by rules and tests, not run. The credit rates are from one documentation page read on one date and cover Gen1 warehouses only. The monitor quota of 10 credits is a demo value. See [docs/cost.md](docs/cost.md).
- All data is synthetic. See [DATA.md](DATA.md).

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.

## License

All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan

Outside code contributions are not accepted. Bug reports by issue are fine. Third-party parts keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
