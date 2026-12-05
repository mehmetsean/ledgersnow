# ledgersnow

A small Snowflake project for finance ledger data, with a DuckDB stand-in for the tests. All data is synthetic, made by synthbiz at a pinned commit ([DATA.md](DATA.md)). Not affiliated with Snowflake Inc.

Status: nothing has run on Snowflake yet. No test and no workflow connects to a Snowflake account.

## The problem

Snowflake has its own objects (stages, COPY INTO with load metadata, streams, tasks, dynamic tables, policies, resource monitors, clones, Time Travel), and this repo has no account to run them on. A ledger load also has a choice to make on each new batch: rebuild the core table from every raw row, or merge only the new rows into it.

## What was measured

- Compares the incremental merge into `CORE` (newest row per `line_id`) with a full rebuild, on DuckDB on this machine, for each synthetic set listed in [docs/benchmark.md](docs/benchmark.md). Both final tables are compared first. Row counts come from the table sizes, not from an engine counter.
- For each Snowflake feature, which of three labels it gets, so a reader can see what was run and what was not:
  - Ran locally: the code ran on this machine, on DuckDB, in Snowpark local testing mode, or as a model of a Snowflake rule. None of it ran on Snowflake.
  - Checked as text: a parser or a rule checker read the SQL and nothing executed it.
  - Written, linted, not run yet: this repo has no local way to run it.

  [docs/fake-limits.md](docs/fake-limits.md) lists the label per feature and which statement kinds sqlglot cannot parse.

## The result

- For the medium synthetic set with 12 months, a full rebuild reads 10.7 times as many input rows as the incremental merge (DuckDB, this machine). This is an input size ratio by construction (rows in `RAW` over rows in the new batch: 3618 over 338), not a speed result. Check: `make check` recomputes the row ratio and both row counts with `scripts/reproduce_readme.py --check`.
- In one recorded session the two timings were about equal at that set ([docs/benchmark.md](docs/benchmark.md)). Nothing reruns them, so this repo makes no speed claim.
- Nothing has run on Snowflake, so there is no Snowflake result. The table under "What ran locally and what did not" gives the label of each area.

## What is built

The repo has table and column names read from synthbiz, a splitter and text checks for Snowflake SQL, rewrites from Snowflake DDL to DuckDB DDL, a migration runner on DuckDB, eleven migrations (schemas, landing and core tables, a stage with two file formats, a pipe, streams, a star schema, a dynamic table, a task graph, a result table, a JSON copy of the chart of accounts, a role to source type map), a model of stages and COPY INTO with load metadata, a model of streams and a MERGE into `CORE` that keeps the newest row per `line_id`, a trial balance, a benchmark of a full rebuild against the incremental merge, one Snowpark Python procedure and one function (run only in Snowpark local testing mode), security as code (roles, grants, a masking policy and a row access policy, with the policy bodies run on DuckDB as macros), cost and release statements as text (resource monitor, warehouse, clustering key, clone and swap), a local demo that writes an HTML report, and a proof script that the repo owner runs by hand against an account. The proof script has never been run against an account. Not built, listed under v0.2 in [docs/spec.md](docs/spec.md): the operations queries and the external stage with its storage integration. The full plan is in [docs/spec.md](docs/spec.md).

## Check it yourself

1. Install: `make setup`
2. Run all checks: `make check`
3. Run the local demo: `make demo`, then open `out/demo/report.html` and `out/demo-planted/report.html` in a browser.
4. Print the proof plan without an account: `.venv/bin/python -m ledgersnow.proof.run --dry-run`

`make check` runs ruff, `mypy --strict` on `src`, `tests`, `benchmarks` and `demo`, a check for dash characters, the SQL text check on every file under `sql/`, `scripts/reproduce_readme.py --check` (it recomputes the numbers that this README and docs/benchmark.md show), and pytest with coverage (at least 90 percent, branch coverage on). `make setup` installs synthbiz from a pinned commit of the sibling repo (see [DATA.md](DATA.md)), so it needs read access to that repo. The private CI path relies on uv being preinstalled on the runner. The CodeQL workflow (`.github/workflows/codeql.yml`) is in place, but its job is skipped while the repo is private, so it has not run yet. The Dependabot file is added when the repo goes public, because its update jobs would use paid Actions minutes on a private repo. The public CI job installs synthbiz from its git URL, so synthbiz must be public before this repo goes public. The dev extra installs `snowflake-snowpark-python[localtest]`, and the Snowpark tests skip with a message if it is missing, and fail instead when the environment variable `CI` is set, so a CI run cannot pass without them. The test run generates a small synthbiz dataset, writes it as CSV and as Parquet (the Parquet files need pyarrow, a dev dependency), and compares the column names of both with `src/ledgersnow/schema.py`. It also loads every table through the COPY model and compares the row counts with the generated data.

### Demo numbers

The demo loads 304 journal lines in 3 batches (78, 96, 130), seed 42, three months. A second COPY loads no file. After a forced reload RAW holds 382 rows and CORE keeps 304. In the second report a planted entry leaves 2025-03 out of balance by 123.45. `make check` recomputes these numbers. Each report carries a label per feature, the trial balance, and the `created_by` column as three roles see it (loader, analyst, viewer). The reports load nothing from outside and say "Synthetic data only".

### Proof script

`docs/proof.md` has the commands, the variables, one table per step and the expected values. The plan has 17 steps and 190 statements (the statements inside the steps, not counting the `USE ROLE` line and the `USE SECONDARY ROLES NONE` line at the start of each step, and not counting the preflight, usage and teardown sections; the dry run prints all of them, and `make check` recomputes both numbers). A run creates one database, two clones, one warehouse, one resource monitor and nine roles with a random 8 digit hex token in their names, drops them in a `finally` block, and writes `evidence/<UTC time>/` with the account, user and region replaced by placeholders. The script reads credentials from environment variables only, and it stops before it creates anything unless `--yes` is given. The tests of the script run it against a fake connection and do not import `snowflake.connector`, and a test checks that. [docs/adr/0010-proof-script.md](docs/adr/0010-proof-script.md) holds the design.

### Other commands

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

To run the proof script tests (a fake connection, no account):

```
.venv/bin/pytest tests/test_proof_names.py tests/test_proof_plan.py tests/test_proof_run.py tests/test_proof_evidence.py tests/test_proof_docs.py --no-cov
```

The settings and the credit rates are explained in [docs/cost.md](docs/cost.md). The clustering key file is optional and makes no speed claim: the documentation describes clustering for tables of multiple terabytes, and this data is far smaller.

To run the benchmark (DuckDB on this machine, not Snowflake):

```
.venv/bin/python benchmarks/run.py --sizes medium --months 12
```

It compares both final tables first and prints the timings only if they match. For the medium set with 12 months (command above) the full rebuild had 10.7 times as many input rows as the incremental merge (DuckDB, this machine). The 10.7 is an input size ratio by construction: rows in `RAW` over rows in the new batch. Row counts come from the table sizes, not from an engine counter, and `make check` recomputes this ratio. Timings vary from run to run, and for the medium set at 12 months the two paths took about the same time in that session, so a rerun can show the full rebuild as faster than the incremental path. [docs/benchmark.md](docs/benchmark.md) records one session, and `make check` compares only the row columns of that table. Quote the row ratio, not a time ratio.

## What ran locally and what did not

| Area | Label |
| --- | --- |
| Tables, views, MERGE, window functions, trial balance | Ran locally on DuckDB |
| COPY INTO and stages, streams | Ran locally as models of the documented rules, not Snowflake |
| Policy bodies (masking, row access) | Ran locally as DuckDB macros |
| Snowpark procedure and function | Ran locally in Snowpark local testing mode (DataFrame API only) |
| All DDL for stages, streams, tasks, dynamic tables, policies, roles, grants, resource monitor, warehouse, clone | Checked as text |
| Pipe | Written, linted, not run yet |
| Everything on an account (the proof script) | Written, linted, not run yet |

## Limits

- DuckDB is not Snowflake. Types, functions, NULL and collation edge cases and identifier case rules can differ. The translation list covers only what the migrations use.
- A passing text check means a parser or a regex rule found no problem. It does not mean Snowflake accepts the statement.
- The rewrites drop `PRIMARY KEY` clauses, so DuckDB does not enforce those keys, as Snowflake does not. A duplicate key is not caught by the local tables.
- The Snowpark procedure and function ran only in Snowpark local testing mode. They were never registered or called on Snowflake, and `sql/snowpark/register.sql` is checked as text only. Local testing mode returns sums as floating point numbers, so very large sums are not exact in that mode.
- The `localtest` extra installs pandas and numpy, which this repo does not pin, so those versions can change between installs.
- The JSON copy ran on DuckDB `JSON` after rewrites in `dialect.py`. How Snowflake stores or flattens a `VARIANT` column was not run.
- The migration runner works on DuckDB only. The proof script runs the migration files as text on an account, without this runner and without the checksum table.
- The proof script was never run against an account. Its plan is checked as text and run against a fake connection that models nothing about Snowflake. The privileges it grants to its run role are our reading of the documentation ([docs/proof.md](docs/proof.md)). It does not create the storage integration, the external stage or the `AUTO_INGEST` pipe, and it does not apply `sql/ops/resource_monitor.sql`.
- The demo report is made of DuckDB results and model results. The label of each feature says which.
- The COPY INTO model is our reading of the Snowflake documentation, run on DuckDB. It is not Snowflake. [docs/fake-limits.md](docs/fake-limits.md) lists each rule and what is not modeled.
- The stage, file formats and COPY statements are checked as text only. The pipe definition is written, linted, not run yet.
- A forced reload duplicates rows in `RAW`. The MERGE into `CORE` on the primary key is the second layer, and a test shows that `CORE` stays the same.
- The stream model and the task graph check are our reading of the documentation. The root and child tasks, the streams and the dynamic table were never created on Snowflake, and whether the dynamic table can refresh incrementally is unknown.
- The statement splitter handles single quotes with doubled or backslash escapes, double quotes, `$$` bodies and comments. A file that ends inside an open quote, `$$` body or comment gets a finding.
- The policy bodies ran on DuckDB as macros. `IS_ROLE_IN_SESSION` there only checks the roles set by `with_session_roles`, and it does not follow the role hierarchy as Snowflake does. Creating roles, grants, attaching the policies and enforcement were not run on Snowflake. The roles and grants are checked as text and by a grant model that applies the rules in [docs/adr/0008-security-as-code.md](docs/adr/0008-security-as-code.md).
- The security files use the database name `LEDGERSNOW_DEV` and the warehouse name `LEDGER_WH`. `sql/ops/warehouse.sql` creates the warehouse (written, not run).
- The resource monitor, the warehouse, the clone and swap statements and the policy reference read are text that was checked by rules and tests, not run. The credit rates are from one documentation page read on one date and cover Gen1 warehouses only. The monitor quota of 10 credits is a demo value. See [docs/cost.md](docs/cost.md).
- Input files read by `FakeStage.put`, `load_migrations`, `install_macros`, `check_file` and `accounts_json` go through `read_plain`, which refuses a symbolic link at the file name and any file that is not regular. `FakeStage.put`, `split_journal_lines` and the proof upload folder write to a new temporary file in the same folder and then rename it onto the target name, so a symbolic link or a hard link at that name is replaced, not written through. A linked folder higher up in the path is followed. The SQL files and `credits.toml` that ship with the package are read with plain `read_text`. See `src/ledgersnow/plainfile.py` and `tests/test_plainfile.py`. `O_NOFOLLOW` and `O_NONBLOCK` exist on macOS and Linux. Windows is not supported.
- `scripts/reproduce_readme.py --check` refuses a README sentence with a listed speed word (such as faster, twice or time ratio) unless the sentence is on its allowed list. It reads listed words, not meaning, so a claim phrased with other words passes.
- All data is synthetic. See [DATA.md](DATA.md).

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.

## License

All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan

Outside code contributions are not accepted. Bug reports by issue are fine. Third-party parts keep their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
