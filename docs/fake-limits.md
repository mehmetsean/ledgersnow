# What the DuckDB fake can and cannot run

Nothing in this repo has run on Snowflake. Each row below says what kind of check is planned or built for a feature. The labels are: "ran locally" (code ran on this machine, on DuckDB for SQL that DuckDB can run), "checked as text" (a parser or a rule read the SQL and nothing executed it) and "written, linted, not run yet" (no local tool can run it).

The column "Built" says whether the row exists in the code today. Built rows: the first row, the window functions row, MERGE, the clustering row (rewrite and a text-checked file), the stages, file formats and COPY INTO row, the pipe row, streams (as a model), tasks (text checks only), dynamic tables (query body and a snapshot model), `VARIANT` with `PARSE_JSON` and `LATERAL FLATTEN`, the Snowpark code, the masking and row access policies (bodies only), roles and grants (text and model only), the resource monitor and warehouse settings (text only) the clone and Time Travel row (statement text only) and the proof script row (its plan is text and a fake connection, nothing ran on an account). Every row of the table is built in that sense.

| Feature | Built | Local status | How it is tested instead |
| --- | --- | --- | --- |
| Schemas, tables with Snowflake types | yes | Ran locally on DuckDB after translation (`dialect.py`) | Column names and types compared with synthbiz, see `tests/test_sql_files.py` |
| Window functions, QUALIFY, aggregates, views | yes | Ran locally on DuckDB: the dedup `QUALIFY`, the trial balance aggregate and the star schema views | Result checks against hand-derived values, a naive Python reference on random ledgers |
| MERGE | yes | Ran locally: the task body of `V008__task_graph.sql` runs on DuckDB as written. The `PRIMARY KEY` is not enforced, as on Snowflake | Result checks with hand-derived `CORE` states, one case per dedup tie-break |
| Stages, file formats, COPY INTO | yes | Ran locally as a model (`fake_copy.py`): DuckDB reads the files and the code applies the load-metadata rule below, with an injected clock. The `CREATE STAGE`, `CREATE FILE FORMAT` and `COPY INTO` statements themselves are checked as text only | Unit and property tests of the model, a run on synthbiz CSV and Parquet output; the SQL text is checked. The model is our reading of the docs, not Snowflake |
| Pipes | yes | Not run | SQL text checked (`sql/migrations/V004__journal_lines_pipe.sql`); written, linted, not run yet |
| Streams (append-only on `RAW`, standard on `CORE`) | yes | Not run. A small Python model of the documented rules runs on DuckDB (`fake_stream.py`) | SQL text checked (`V005__streams.sql`); model tests are labeled as a model |
| Tasks, task graphs, `SYSTEM$STREAM_HAS_DATA`, schedules | yes | Not run. The MERGE in the child task body runs on DuckDB through `merge_core` | A structural check of the DDL (see below); "written, linted, not run yet" |
| Dynamic tables | yes | The query body ran as a view on DuckDB. `TARGET_LAG`, `REFRESH_MODE` and refresh behavior are not run | DDL checked for required clauses and a lag of at least 60 seconds; a snapshot table kept in step by period is compared with the view |
| `VARIANT`, `PARSE_JSON`, `LATERAL FLATTEN` | yes | Ran locally on DuckDB after the rewrites in `dialect.py`: the shipped insert and the shipped view run as `JSON`, `json()` and `UNNEST`. Not run on Snowflake | The flattened rows equal the rows of the synthbiz CSV; a property test on random accounts |
| Masking and row access policies | yes | Ran locally on DuckDB as macros (`policy.py`): the two bodies in `sql/security/policies.sql` run as written, under a role set from `with_session_roles`. Attaching the policies and enforcement are not run | Body logic tests on the planted rows of `labels.csv`, a hypothesis test; the CREATE and ALTER statements are checked as text |
| Roles and grants | yes | Not run. `grants.py` parses the files into a grant model and checks it | The model is checked for the least privilege rules below; the statements are checked as text |
| Resource monitor, warehouse settings | yes | Not run | Structural rules in `sqlcheck.py` and tests on the files in `sql/ops/` (`tests/test_ops_sql.py`, `tests/test_sqlcheck.py`); written, linted, not run yet |
| Zero-copy clone, Time Travel (`AT`, `BEFORE`), UNDROP | statements only | Not run (DuckDB has neither). `release.py` builds the clone, the database swap and a policy reference read as text. `UNDROP` is a statement in the plan of the proof script and is not in `release.py` | One tested function builds the text, a property test checks every output with `sqlcheck`, and a rule refuses an `AT` or `BEFORE` clause in a statement that writes and is not a clone (`tests/test_release.py`) |
| Clustering keys | rewrite and file | The key is removed in translation (`dialect.py`, tested with a hand-written statement). `sql/ops/clustering.sql` is not run | Text check and a check that both key columns exist in the table; no performance claim |
| Snowpark stored procedure and UDF code | yes | Ran only in Snowpark local testing mode (the DataFrame API only), never registered or called on Snowflake | Hand-derived results, a test on synthbiz lines, a property test; the register SQL (`sql/snowpark/register.sql`) is checked as text and compared with the handler files |
| Anything on a real warehouse (credits, latency, refresh timing) | script only | Not run | The proof script ([proof.md](proof.md)) that the owner runs by hand. Its plan is checked as text (`tests/test_proof_plan.py`) and run against a fake connection (`tests/test_proof_run.py`). It was never run against an account |

## What the COPY model does

`copy_into` in `fake_copy.py` is our reading of the Snowflake documentation, not Snowflake. Rules, each with a test:

- A staged file has a name, a SHA-256 of its bytes and a staging time. `FakeStage.put` copies a file into the stage folder and always overwrites a file of the same name, as if `OVERWRITE = TRUE` was set. The staging time is the injected clock.
- A file is skipped as loaded when the table has a load record with the same file name and checksum that is at most 64 days old. A file with new content under an old name has a new checksum, so it loads again. This rule is not verified on Snowflake. Sources read for this page, not re-checked against a running account: https://docs.snowflake.com/en/user-guide/data-load-considerations-load and https://docs.snowflake.com/en/sql-reference/sql/copy-into-table (both returned HTTP 200 on 2026-11-25).
- A file with no such record that was staged more than 64 days ago has an unknown status. It is skipped and counted as uncertain, unless `load_uncertain` or `force` is set.
- Simplification: the model does not look at when the table was first loaded. Snowflake's own text for the 64 day case has an extra condition about the first load into the table, which this repo did not read in full and does not model. So a file staged more than 64 days ago with no record is counted as uncertain even when the table is only a few days old. A test pins this (`test_uncertain_ignores_the_age_of_the_first_load`). Real status can differ.
- `force` loads every matched file, whatever the history says. Rows are duplicated, and the history gets a second row for the same file and checksum (the file is then listed twice, each with its own `loaded_at`). A test shows both.
- The `pattern` is a regular expression that must match the whole file name.
- All matched files load in one transaction. If one file fails (wrong columns, a value that does not convert), no rows and no load records of that call stay. This follows the `ABORT_STATEMENT` default.
- The format comes from the file suffix: `.csv` uses `LEDGER_CSV`, `.parquet` uses `LEDGER_PARQUET`. Both names are created in `V003__stage_and_file_formats.sql`, and a test compares them with the Python names.
- The column names of a file must equal the names in `schema.py`, in the same order, for CSV and for Parquet. The Snowflake COPY INTO page (https://docs.snowflake.com/en/sql-reference/sql/copy-into-table, HTTP 200 on 2026-11-25) describes the `MATCH_BY_COLUMN_NAME` copy option; how it treats CSV and Parquet is not verified here. The model is stricter on purpose: it always compares names and order.
- An empty CSV field loads as NULL (the file format sets `NULL_IF = ('')`). An empty string inside a Parquet file loads as an empty string.
- Load columns are filled: `_batch_id` from the argument, `_file_name`, `_file_row_number` (1 based, in file order; the model uses `row_number() OVER ()` with no ORDER BY, and a test on 5000 rows checks the order on DuckDB) and `_loaded_at` (the injected clock, as UTC).
- Equality of `_file_row_number` with `METADATA$FILE_ROW_NUMBER` on Snowflake is unverified, including how a header row is counted.
- Naive datetimes passed as `now` or at `put` are read as UTC. Aware ones are converted to UTC. A test covers both.
- `FakeStage.put` refuses a source that is a symbolic link or not a regular file. It writes the staged file to a new temporary file in the stage folder and renames it onto the staged name, so a symbolic link or a hard link already at that name is replaced and the file it pointed to is not changed. A folder already at that name is a clean error. `O_NOFOLLOW` covers only the last part of a path: if the stage folder itself is a link, the model follows it. These flags need macOS or Linux.
- `FakeStage.put` refuses a source larger than 50 MB (`MAX_FILE_BYTES`). That is a limit of the model. Snowflake's own PUT limit is not checked here.
- `_batch_id` is set only by the model, from the `batch_id` argument (NULL when not given). The SQL in `sql/load/copy_journal_lines.sql` and `V004__journal_lines_pipe.sql` does not set it, so it stays NULL there. The two SQL files also differ from the model and from each other: the bulk COPY reads the stage root and selects files with `PATTERN`, the pipe reads the `journal_lines/` prefix and is CSV only, and only the bulk COPY sets `ON_ERROR`. The model has one flat stage and a regular expression.
- The load history lives in the table `META.load_history`, created by the model on first use. Snowflake keeps this metadata itself. The table exists only in the fake.

Not modeled: compression, `ON_ERROR` values other than the abort default, `PURGE`, `VALIDATION_MODE`, pipe load metadata (14 days in the documentation), the rule that a pipe and a bulk COPY should not load the same files, and transformations in the COPY statement. The model reads the files with DuckDB, so DuckDB's CSV and Parquet rules apply, not Snowflake's.

The second layer of reload safety is the MERGE into `CORE` on the primary key (see below). A forced reload still duplicates rows in `RAW`, and a test shows that `CORE` stays the same.

## What the stream and MERGE model does

`FakeStream` in `fake_stream.py` and `merge_core` in `warehouse.py` are our reading of the Snowflake documentation, not Snowflake. Rules, each with a test:

- An append-only stream returns the rows inserted since the last consume, as `INSERT` with `METADATA$ISUPDATE` false. It never returns a delete. The offset is the largest DuckDB `rowid` consumed, so the model assumes the source only gets inserts, as `RAW` does with COPY.
- A standard stream compares the source with a snapshot kept at the last consume, by key columns. A new key is an insert, a missing key is a delete, and a changed row is a delete and an insert pair with `METADATA$ISUPDATE` true. A rewrite with the same values gives nothing. This path is exercised by tests only, because the flow never deletes from `CORE` and no step consumes the standard stream.
- A stream starts as if it was created on an empty table: every row already in the source is pending on the first read.
- `consume` moves the offset to the current state and a second read is empty. Two streams on one table keep separate offsets. Each source gets its own state table: the name holds the length of the schema name, so `A_B.C` and `A.B_C` never share one.
- `merge_core` copies the pending rows into the table `RAW.journal_lines_stream`, runs the MERGE from the child task body in `V008__task_graph.sql`, and moves the offset, all in one transaction. A failure leaves the offset and the list of changed periods as they were. Inside an open transaction it raises a clean error.
- The MERGE source keeps one row per `line_id`: newest `_loaded_at`, then largest `_file_name`, then largest `_file_row_number`. Two rows with the same key in one batch therefore give no nondeterministic MERGE error.
- The MERGE updates a matching `CORE` row only when the source `_loaded_at` is the same or newer (`WHEN MATCHED AND s._loaded_at >= t._loaded_at`), so a load with an older clock cannot overwrite a newer row. The same rule guards `CORE.chart_of_accounts`. When two loads carry the same `_loaded_at` the later merge wins, because `CORE` does not keep the file name. Putting older content back under the same file name is skipped earlier by the COPY model (same name and checksum), so it never reaches the stream. A test records this. Snowflake may treat such a file differently.
- `merge_core` records the period of each pending row and the period of the existing row with the same `line_id` in `META.dirty_periods`, so a correction that moves a line to another period refreshes both periods.
- `build_mart` creates the view `MART.dt_trial_balance_monthly` from the dynamic table query, and keeps the table `MART.trial_balance_snapshot` equal to that view by refreshing the changed periods. The snapshot is a fake of the refresh and not a Snowflake object. `full=True` rebuilds it from the view.
- `dim_account`, `dim_period` and `fct_gl_line` are views over `CORE` (`V006__star_schema.sql`), so they follow `CORE` at once. `dim_period` reads the year and the month from the period text `YYYY-MM`.

Not modeled: stream staleness, the stream offset on a clone, `SHOW_INITIAL_ROWS`, the `COPY_TRACKING` columns, schedule jitter, and what `SYSTEM$STREAM_HAS_DATA` returns on a real account.

## What the task graph check does

`check_task_graph` in `sqlcheck.py` reads every `CREATE TASK` and `ALTER TASK ... RESUME` statement of one file. It reports: a task created twice, a predecessor that is not created in the file, a cycle, more than one root task in one graph, more than 1000 tasks, more than 100 predecessors or 100 children for one task, a task that is never resumed, and a parent resumed before its child. The limits come from https://docs.snowflake.com/en/user-guide/tasks-graphs (read 2026-11-25). The body after `AS` of every task must also parse with sqlglot. A graph that spans two files is not checked as one graph. Each rule has a negative test in `tests/test_task_graph.py`.

## What `dialect.py` does today

`to_duckdb(statement)` returns None for the statement kinds in `SKIPPED` (each has a reason), and otherwise applies these rewrites to code outside strings and comments, each with a test in `tests/test_dialect.py`:

- `NUMBER(p,0)` becomes `BIGINT` for p up to 18, and `DECIMAL(p,0)` above that. `NUMBER(p,s)` becomes `DECIMAL(p,s)`.
- `TIMESTAMP_NTZ` and `TIMESTAMP_NTZ(n)` become `TIMESTAMP`.
- A `PRIMARY KEY` clause is dropped, because Snowflake does not enforce it and DuckDB does. The fake follows Snowflake.
- A `CLUSTER BY (...)` clause is dropped.
- `VARIANT` becomes `JSON`. `PARSE_JSON(` becomes `json(`.
- `LATERAL FLATTEN(INPUT => t.col) f` becomes `LATERAL (SELECT UNNEST(CAST(t.col AS JSON[])) AS value) f`. The input must be a table column that holds an array, and the alias is required. The `path` and `index` columns of FLATTEN are not provided.
- `x:name` becomes `json_extract(x, '$.name')`, and `x:name::TYPE` becomes `CAST(json_extract_string(x, '$.name') AS TYPE)`. Only one unquoted name after the colon is handled. A nested path (`v:a.b`), a second colon (`v:a:b`), an array index (`v:a[0]`) and a quoted name (`v:"A b"`) raise `DialectError`, and so does any `FLATTEN` that is not `LATERAL FLATTEN(INPUT => t.col) alias` (for example `FLATTEN(INPUT => PARSE_JSON(...))` or `FLATTEN(t.doc)`). Text inside strings and comments is not changed, and a plain `a::TYPE` cast is not a path.

## sqlglot on each statement kind

Checked with sqlglot 30.35.0, Snowflake dialect, by `tests/test_sqlcheck.py` (`test_sqlglot_result_by_kind` and `test_sqlglot_cannot_parse_row_access_policy`). "Parsed" means sqlglot returns a typed tree. "Command" means sqlglot falls back to a generic command and says nothing about the clauses. "Error" means it raises a parse error.

| Statement kind | sqlglot result | How `sqlcheck.py` checks it |
| --- | --- | --- |
| CREATE STREAM | Command | Regex rule: needs `ON TABLE name` (or `CLONE name`) |
| CREATE TASK | Command | Regex rule: `SCHEDULE` or `AFTER` but not both, a root task has `WHEN`, an `AS` body |
| CREATE DYNAMIC TABLE | Parsed | Regex rule: `TARGET_LAG` of at least 60 seconds or `DOWNSTREAM`, `WAREHOUSE`, an `AS` query |
| CREATE MASKING POLICY | Command | Regex rule: return type equals the first argument type |
| CREATE ROW ACCESS POLICY | Error | Regex rule: `RETURNS BOOLEAN ->`. The parser is not called for this kind |
| CREATE PIPE | Command | Regex rule: needs `AS COPY INTO` |
| CREATE RESOURCE MONITOR | Command | Regex rule: `CREDIT_QUOTA` a plain number above 0, at least one trigger, each percent above 0 (the documentation allows values above 100), no commas between triggers, every action one of `NOTIFY`, `SUSPEND`, `SUSPEND_IMMEDIATE`, `FREQUENCY` one of `DAILY`, `WEEKLY`, `MONTHLY`, `YEARLY`, `NEVER`, and `START_TIMESTAMP` (needed when `FREQUENCY` is not `NEVER`) that is `IMMEDIATELY` or a quoted timestamp, and `END_TIMESTAMP` that is a quoted timestamp. A quoted timestamp is a date, an optional time and an optional time zone such as `UTC` or `-08:00`, for example `'2026-12-01 00:00 UTC'` |
| CREATE WAREHOUSE | Parsed | Regex rule: `WAREHOUSE_SIZE` that is a size in `credits.toml`, `AUTO_SUSPEND` as a whole number from 1 to 86400 (0 and NULL never suspend, per the documentation; the cap is this repo's choice), `AUTO_RESUME = TRUE`, `INITIALLY_SUSPENDED` (when present) `TRUE` or `FALSE` and `MAX_CLUSTER_COUNT` from 1 to 300 (the largest maximum in the table on the [multi-cluster page](https://docs.snowflake.com/en/user-guide/warehouses-multicluster), read 2026-11-25; the same page says Snowsight offers at most 10). A quoted size or a synonym such as `'X-Small'` or `'2X-Large'` is accepted and mapped to the stored size |
| ALTER WAREHOUSE | Command | Regex rule: `SET`, `SUSPEND` or `RESUME`, with the same checks on `WAREHOUSE_SIZE`, `AUTO_SUSPEND`, `AUTO_RESUME` and `MAX_CLUSTER_COUNT`. `INITIALLY_SUSPENDED` is refused, because the [alter-warehouse](https://docs.snowflake.com/en/sql-reference/sql/alter-warehouse) page (read 2026-11-25) says it does not apply when altering a warehouse |
| CREATE DATABASE | Parsed | Regex rule: an `AT` or `BEFORE` clause must be `OFFSET => -n` with n from 1 to 86400 (the same cap as `release.py`), and `OR REPLACE` is refused with it. For every statement kind, `AT` or `BEFORE` is a finding in `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `COPY`, `TRUNCATE` and in any `CREATE` that is not `CREATE ... name CLONE name`, so `CREATE TABLE AS SELECT`, `CREATE VIEW` and `INSERT ... SELECT` with such a clause are refused. A plain `SELECT` is allowed |
| ALTER DATABASE | Command | Regex rule: `SWAP WITH` (two different names), `RENAME TO`, `SET` or `UNSET` |
| CREATE ROLE | Command | Regex rule: `CREATE ROLE name` |
| ALTER TASK | Command | Regex rule: `RESUME`, `SUSPEND`, `REFRESH` or a `SET`, `UNSET`, `MODIFY` form |
| ALTER TABLE ... POLICY | Command | Regex rule: the masking set and unset, row access add and drop forms |
| CREATE PROCEDURE, CREATE FUNCTION | Parsed | Regex rule: Python language, `RUNTIME_VERSION`, `RETURNS`, one `.py` file in `IMPORTS`, a `HANDLER` of the form `module.function`, and for a procedure `PACKAGES` with `snowflake-snowpark-python`. The rule is narrower than Snowflake on purpose: this repo registers Python routines from stage files only |
| GRANT, REVOKE | Parsed for one named object; Command for `GRANT ROLE` and the `ALL` and `FUTURE` forms (`tests/test_sqlcheck.py`, `test_sqlglot_result_for_grant_forms`) | Rule: the statement must be one of the forms `parse_grants` reads (see below), the target role must not be `ACCOUNTADMIN` or `PUBLIC`, and `ACCOUNTADMIN` must not be the role that is granted; REVOKE is refused |
| CREATE STAGE, FILE FORMAT, TABLE, SCHEMA, COPY (including the transforming form with `METADATA$FILENAME` used in `sql/load/copy_journal_lines.sql`) | Parsed | Parse only |

A statement that sqlglot returns as a generic command and that no rule covers is reported as a finding, so no statement passes unchecked. The regex rules read normalized text (comments removed, upper case, single spaces). They check the clauses named above and nothing else: a statement can pass the rule and still fail on Snowflake.

## What the Snowpark and JSON parts do

The handlers are in `src/ledgersnow/snow/`. They ran only in Snowpark local testing mode (`snowflake-snowpark-python` 1.58.0 with the `localtest` extra, pinned in the dev extra). Nothing was registered on or called from Snowflake.

- `reconcile(session, period)` checks the period (`YYYY-MM`), reads `CORE.journal_lines` for it with the DataFrame API, and merges one row into `META.reconcile_result`. A second call for the same period updates the row. A period with no lines gives a row of zeros and the summary `period YYYY-MM: no lines found, wrote a row of zeros`. A bad period raises `ReconcileError` and writes nothing. The procedure needs the table `META.reconcile_result` to exist (`V009__reconcile_result.sql`).
- Observed with the pinned version in local testing mode, and covered by tests: `Table.merge`, `agg`, `filter` and `save_as_table` work; sums come back as floats, so the handler converts them to integers (very large sums are not exact in that mode); a function whose annotation is `str | None` is rejected by `session.udf.register`, so the test registers a lambda that calls `aging_bucket`.
- `aging_bucket(days)` returns `NOT_DUE` below 0, `0_30`, `31_60`, `61_90` and `91_PLUS`, and None for None. The test registers a lambda that calls `aging_bucket` in local testing mode and calls that on a DataFrame, including a null. `aging_bucket` itself was not registered.
- `sql/snowpark/register.sql` imports the two handler files from `RAW.ledger_stage`. Only the proof script uploads them (`PUT` statements built in `plan.py`), and it was never run.
- How Snowflake maps a `NUMBER` argument to a Python value in a function is not verified here. The register SQL uses `RUNTIME_VERSION = '3.12'`, which was not checked against the versions Snowflake offers.
- `semi.py` writes one JSON array from the synthbiz `chart_of_accounts.csv` (an empty CSV field becomes null), checks the text before any insert (valid JSON, no duplicate keys, no `NaN`, an array of objects with exactly the table columns and text or null values, at most 5,000,000 bytes), and inserts it with `sql/load/insert_accounts_json.sql`. The flattened view `MART.chart_of_accounts_json_flat` gives one row per account.

## What the policy macros and the grant model do

`policy.py` and `grants.py` are our reading of the Snowflake documentation, run on DuckDB and in Python. They are not Snowflake. Rules, each with a test:

- `install_macros` runs the body text of the policy file as DuckDB SQL, so the file must be trusted (this repo's own `sql/security/policies.sql`). It reads at most 1,000,001 bytes. It is not a sandbox for untrusted SQL.
- `install_macros` turns each `CREATE ... MASKING POLICY` and `CREATE ... ROW ACCESS POLICY` in a file into a DuckDB macro with the same name and the same body text. The argument types and the return type are dropped. `ALTER TABLE ... POLICY` statements are skipped (checked as text). Any other statement kind raises `PolicyError`.
- `IS_ROLE_IN_SESSION(r)` is a macro that is true when the upper case of `r` is in `META.session_roles`, the table that `with_session_roles` replaces. Snowflake also counts the roles that a session role inherits. The macro does not, so a test under `LEDGER_VIEWER` does not show what `SYSADMIN` sees.
- The mask is the fixed text `***MASKED***`, also for NULL. A role set without `LEDGER_ANALYST` (including the empty set) sees the mask. Any role set with it sees the value unchanged.
- The row access body is true when one mapped `source_type` of a session role equals the argument. The mapping is `SECURITY.role_source_map`, filled by `V011__security_mapping.sql`. A NULL `source_type` is not visible. `LEDGER_LOADER` is mapped to every source type because a MERGE under a row access policy must see the rows it matches. The loader still sees the mask in `created_by` when it reads, and the MERGE does not need the clear value. `SYSADMIN` is not in `role_source_map`, so the row policy would hide every row from it unless it also holds a mapped role in the session. `LEDGER_VIEWER` is not mapped to `MANUAL` or `OPENING` on purpose.
- A DuckDB macro is inlined, so a caller column with the name of a column inside the policy body is captured by the body. The map columns are named `role_name` and `allowed_source_type` so they do not share a name with any `journal_lines` column, and a test checks this.
- `parse_grants` reads `GRANT ROLE a TO ROLE b` and `GRANT privileges ON [FUTURE|ALL] object TO ROLE r` with the object kinds table, view, dynamic table, schema, database, warehouse, stage, file format, stream, task and pipe. It refuses REVOKE, quoted names, grants to users or shares, procedures and any other form with a `GrantError`. A role grant with a trailing `WITH GRANT OPTION` (`GRANT ROLE a TO ROLE b WITH GRANT OPTION`) is one of those other forms and is refused, so a grant option on a role grant cannot pass unseen. Names are upper cased.
- `check_least_privilege` reports: a non-owner role with OWNERSHIP, any grant to `PUBLIC`, `ALL PRIVILEGES`, `ACCOUNTADMIN` granted to a role, a role cycle, a non-owner role with a grant `WITH GRANT OPTION`, a top level role (one not granted to another non-owner role) whose inherited `USAGE` warehouses are not exactly `LEDGER_WH`, a loader role (`LEDGER_LOADER`) with any privilege that touches schema `MART`, and a reader role (`LEDGER_ANALYST`, `LEDGER_VIEWER`) with a write privilege: `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `WRITE`, `MODIFY`, `OPERATE`, `MANAGE GRANTS`, `OWNERSHIP`, `ALL PRIVILEGES`, `CREATE` or `APPLY` alone, or any privilege that starts with `CREATE ` or `APPLY ` (for example `CREATE SCHEMA`). A grant on a whole database (`ALL` or `FUTURE ... IN DATABASE`, or a non-`USAGE` grant `ON DATABASE`) and a grant on an object name with no schema part count as touching every schema. Privileges are inherited along `GRANT ROLE` edges. The database name `LEDGERSNOW_DEV` and the warehouse `LEDGER_WH` are written into the SQL files, and `sql/ops/warehouse.sql` creates `LEDGER_WH` (written, not run).

## What the cost and release code does

- `sql/ops/resource_monitor.sql`, `warehouse.sql` and `clustering.sql` pass `python -m ledgersnow.sqlcheck sql`. Nothing in them ran on Snowflake. [cost.md](cost.md) lists the settings.
- `release_statements(db, at_offset_seconds=..., clone_name=...)` returns three statements: `CREATE DATABASE clone CLONE db` (with `AT (OFFSET => -n)` when an offset is given), `USE SCHEMA clone.INFORMATION_SCHEMA` and a `SELECT * FROM TABLE(POLICY_REFERENCES(...))` read of `CORE.JOURNAL_LINES` on the clone. `swap_statements(a, b)` returns `ALTER DATABASE a SWAP WITH b`. Neither function connects to anything.
- A database or clone name must match `[A-Z_][A-Z0-9_]{0,59}`. This is a little narrower than `[A-Z0-9_]{1,60}`: a leading digit is refused, because an unquoted identifier does not start with a digit. A name that is on the reserved keyword list of the [Snowflake documentation](https://docs.snowflake.com/en/sql-reference/reserved-keywords) (92 words, read 2026-11-25, stored as `RESERVED` in `release.py`) or a keyword of the sqlglot Snowflake tokenizer is refused too, because the statement would not parse. The text check also refuses a clone with the same name as its source, for any object kind. Anything else raises `ReleaseError`. The offset is a whole number from 1 to 86400 seconds (one day, the default retention in the documentation read for [cost.md](cost.md)). A bool, a float or a string is refused. A swap needs two different names.
- `warehouse_credits(size, seconds, rates, min_billed_seconds)` in `credits.py` turns the seconds of one warehouse run into credits with the rates in `credits.toml`. A run shorter than the minimum is billed the minimum, and zero seconds is zero credits. The tests compare it with the billing table on the documentation page named in `credits.toml`.
- Not modeled: what a clone of a real database contains, whether the policy read returns rows, and the credits a real run uses.

## Cannot run locally

- Real stages, `PUT`, `COPY INTO` with load metadata, Snowpipe.
- Streams, tasks, task graphs and their timing (the model above is not Snowflake).
- Dynamic table refresh and its refresh mode.
- Role hierarchy, `IS_ROLE_IN_SESSION`, policy attachment.
- Clone, Time Travel, UNDROP, clustering behavior.
- Credits, latency, warehouse start time.
- Registering or calling the Snowpark procedure and function, and loading, storing or flattening a real `VARIANT` column.

A LocalStack Snowflake emulator is not used. The reason and the sources are in [spec.md](spec.md).
