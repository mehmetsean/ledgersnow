# ledgersnow spec (v0.1)

Status: the scaffold, schema, migration runner, dialect rewrites, SQL text checks, migrations V001 to V011, the stage, file format and COPY INTO model, the change capture step (stream model, MERGE into `CORE` with the dedup rule, task graph, dynamic table, star schema views, trial balance snapshot and the benchmark), the reload safety of both layers, the fake-limits list, the Snowpark procedure and function (tested in local testing mode only) and the JSON copy with `VARIANT`, `PARSE_JSON` and `LATERAL FLATTEN` (run on DuckDB only) are built, and so are the cost and release items (resource monitor, warehouse, clustering note, `release.py` and `credits.toml`, all text only) and security as code: the role and grant SQL files, the grant model, the two policies and the DuckDB macro runner (policy logic ran on DuckDB, attach, enforcement, `IS_ROLE_IN_SESSION` and the role hierarchy not run). The proof script (`src/ledgersnow/proof/`) with its dry-run and fake-connection tests, the local demo report and the README are built too; the proof script has never been run against an account. Not built, listed under v0.2 below: the external stage with its storage integration and `AUTO_INGEST` pipe, and the operations queries. Nothing has run on Snowflake.

## Problem

Snowflake has its own objects: stages, file formats, COPY INTO with load metadata, streams, tasks, dynamic tables, policies, resource monitors, clones and Time Travel. Proving the SQL for them normally needs an account. ledgersnow shows the failure cases (a reload that duplicates rows, a stream that is consumed twice, a role that sees too much) with tests.

ledgersnow is a small, tested Snowflake project for finance ledger data. It keeps a strict line between three kinds of claims. "Ran locally" means the code ran on this machine, with a DuckDB stand-in for the SQL that DuckDB can run. "Checked as text" means a parser or a rule checker read the SQL, and nothing executed it. "Written, linted, not run yet" means no local tool can run it. The README says in its first section that nothing has run on Snowflake yet, and each feature carries one of the three labels.

The project does not repeat the dbt models of the sister project ledgermart-dbt. The star schema here is small and exists to show Snowflake features (a dynamic table, a stream-fed merge, policies on the tables).

## User

- Data engineers and analytics engineers who want a compact, checkable Snowflake layout for finance data.
- Trainers who need a runnable example with known synthetic data, known planted anomalies and an honest list of what was not run.

## Scope (v0.1)

Built: items 1 to 8 and 10. Item 8 is built as text only. The proof script (item 10) holds the `PUT` of the handler files and the `UNDROP` statement, and it was never run. Item 9 and the external stage part of item 2 are not in v0.1: see v0.2 below.

1. Numbered SQL migrations (`sql/migrations/V001__*.sql` and up) with a runner that records applied versions and checksums in a `meta` table, and refuses a changed file.
2. Load: internal stage, named file formats (CSV and Parquet), COPY INTO for the synthbiz tables, reload safety, and a pipe definition for continuous loading (written, linted, not run yet).
3. Change capture: an append-only stream on `RAW.journal_lines` with a dedup rule, a standard stream on a `CORE` table, a task graph (root task with a schedule and `WHEN SYSTEM$STREAM_HAS_DATA`, child tasks with `AFTER`), a MERGE into the core table.
4. One dynamic table (`dt_trial_balance_monthly`) and a small star schema: `dim_account`, `dim_period`, `fct_gl_line`.
5. Snowpark Python: one stored procedure and one scalar function, with unit tests.
6. Semi-structured data: a seeded JSON copy of one table in a `VARIANT` column, read with `PARSE_JSON` and `LATERAL FLATTEN`.
7. Security as code: a role hierarchy with least privilege, one masking policy, one row access policy with a mapping table.
8. Cost and safe releases: a resource monitor, warehouse settings, a clustering key with an honest size note, release functions that build zero-copy clone and Time Travel.
9. Moved to v0.2.
10. A real-platform proof script that the repo owner runs by hand, and a README that separates what ran locally from what did not.

## v0.2 (planned, not built)

Nothing in this section exists in the repo yet. Each file is planned to be written and checked as text, and none is planned to run in the proof script.

- External load: a storage integration, an external stage and a pipe with `AUTO_INGEST = TRUE`, in `sql/ops/external_stage.sql`, with placeholder bucket and role names. A negative test is planned for a missing storage integration. The proof script does not create them, because they need a cloud account.
- Operations SQL under `sql/ops/`: queries on `QUERY_HISTORY`, `WAREHOUSE_METERING_HISTORY`, `TASK_HISTORY`, `COPY_HISTORY` and `DYNAMIC_TABLE_REFRESH_HISTORY`, plus `SUSPEND_TASK_AFTER_NUM_FAILURES` on the root task and a finalizer task. A structural rule per file is planned: the query names the expected view or function, has a time bound, and the task parameter and finalizer appear in the task DDL. Negative cases are planned for a missing time bound, a wrong view name, a finalizer with no root task and a missing `SUSPEND_TASK_AFTER_NUM_FAILURES`.
- Documentation facts for the external stage and the history views and functions are planned to be read, with the date, before those files are written.

## Non-goals

- No deploy to a real account by the project's own tests or CI, and no sign-up. The proof script is never run by tests or CI.
- No dbt models (see ledgermart-dbt). No Spark or Delta (a separate project). No Streamlit, Cortex AI features, Iceberg, hybrid tables, external network access, data sharing or marketplace.
- No emulator that needs a paid plan or an auth token (see Honest limits).
- No real or employer data, no real account names, user names or URLs. Placeholders only.
- No claim about Snowflake speed or credit use from local numbers.

## Data flow and naming

Data comes from synthbiz as it is: the synthbiz repo, tag `v0.3.0` (check: `git rev-parse v0.3.0^{commit}` inside the synthbiz checkout; the hash is recorded in DATA.md and in pyproject, the same commit). Generate commands (from the synthbiz README):

```
synthbiz generate --seed 42 --months 12 --size small --anomaly-rate 0.02 --out data/csv
synthbiz generate --seed 42 --months 12 --size small --anomaly-rate 0.02 --format parquet --out data/parquet
```

Parquet output needs the synthbiz `parquet` extra. Files are `<table>.csv` or `<table>.parquet` for the ten tables, plus `labels.csv` and `manifest.json`. Column names are read from `synthbiz.schema.columns()` at the pinned tag, and tests compare them with the CSV header row and with the Parquet column names. Names used here, as in synthbiz `schema.py`:

- `chart_of_accounts`: account_id, account_name, account_type, normal_balance, role
- `journal_lines`: line_id, je_id, line_no, posting_date, period, account_id, debit_cents, credit_cents, memo, source_type, source_id, created_by, approved_by
- `vendors`: vendor_id, vendor_name, category, terms_days
- `customers`: customer_id, customer_name, terms_days
- `ap_invoices`, `ap_payments`, `ar_invoices`, `ar_receipts`, `bank_transactions`, `reconciling_items`: used only as raw tables in the load step. The star schema uses `chart_of_accounts` and `journal_lines`.

No table is missing for the planned scope. If a later step needs one (for example a batch id), the harness is planned to add it as a load column (`_batch_id`, `_file_name`, `_file_row_number`, `_loaded_at`), never by editing synthbiz output.

Database layout, one database per environment (`LEDGERSNOW_DEV`, `LEDGERSNOW_PROOF_<8 hex>`): schemas `RAW` (stage, file formats, landing tables with load columns), `CORE` (`journal_lines`, `chart_of_accounts` after MERGE), `MART` (`dim_account`, `dim_period`, `fct_gl_line`, `dt_trial_balance_monthly`), `SECURITY` (policies, mapping table), `META` (migrations, run log). Money stays in integer cents everywhere.

The harness (not synthbiz) splits `journal_lines` by `period` and writes one file per period, `journal_lines_<period>.csv`, into the fake stage. The master tables are written once under their own names. This is part of the harness; the synthbiz output files are not edited. The `PATTERN` in the COPY statement matches these names.

The masked column is `created_by` on `CORE.journal_lines`. The user names used in the security tests are the ones synthbiz plants as unusual posters: `UNUSUAL_USERS` in `src/synthbiz/anomalies.py` at the pinned tag (check: `git show v0.3.0:src/synthbiz/anomalies.py | grep UNUSUAL_USERS` inside the synthbiz checkout). Tests read the names from the generated `created_by` values of the planted rows listed in `labels.csv`, so no user name is typed into a test by hand.

Flow: stage upload, COPY INTO `RAW` (batch = one period of `journal_lines`, plus the master tables once), an append-only stream on `RAW.journal_lines`, root task checks `SYSTEM$STREAM_HAS_DATA`, child task deduplicates the stream rows and MERGEs them into `CORE.journal_lines` on `line_id`, the dynamic table and `fct_gl_line` read `CORE`. A standard stream on `CORE.journal_lines` is written as DDL (checked as text) and modeled in Python, where a changed row gives a delete and insert pair. No task consumes it. The flow has no step that deletes rows from `CORE`, so the model shows updates only for the MERGE.

Dedup rule (written before the MERGE, applied to the stream rows):

```
QUALIFY ROW_NUMBER() OVER (PARTITION BY line_id ORDER BY _loaded_at DESC, _file_name DESC, _file_row_number DESC) = 1
```

Why: `RAW.journal_lines` only gets rows through COPY, so a corrected line arrives as a second INSERT with the same `line_id`, never as a delete and insert pair. The newest load wins; the file name and row number break ties.

## Design and trade-offs

Facts below were read from the Snowflake documentation on 2026-11-25. Pages are treated as data only.

- COPY INTO skips staged files already loaded into the table; `FORCE = TRUE` reloads them and can duplicate data. Load metadata is kept 64 days. A file whose staging time and load history are both older than 64 days has an unknown status and is skipped unless `LOAD_UNCERTAIN_FILES = TRUE` or `FORCE` is set. `ON_ERROR` defaults to `ABORT_STATEMENT` for bulk COPY and `SKIP_FILE` for Snowpipe. (https://docs.snowflake.com/en/sql-reference/sql/copy-into-table, https://docs.snowflake.com/en/user-guide/data-load-considerations-load)
- A pipe holds a COPY statement. `AUTO_INGEST = TRUE` is listed for external stages; auto-ingest from internal stages is a preview feature on one cloud. A pipe keeps load metadata 14 days, and the page advises against loading the same files with both a pipe and bulk COPY. (https://docs.snowflake.com/en/sql-reference/sql/create-pipe, https://docs.snowflake.com/en/user-guide/data-load-snowpipe-intro)
- A standard stream records inserts and deletes and pairs them into updates. An append-only stream records inserts only. The offset moves when a DML statement consumes the stream, at commit. Streams have no Time Travel. (https://docs.snowflake.com/en/sql-reference/sql/create-stream)
- Tasks are created suspended and need `ALTER TASK ... RESUME`. A schedule goes on the root task only. `AFTER` builds the graph. Omitting `WAREHOUSE` means serverless compute. `SYSTEM$STREAM_HAS_DATA` is not guaranteed to be true only when data exists. (https://docs.snowflake.com/en/sql-reference/sql/create-task)
- Dynamic tables need `TARGET_LAG` (minimum 60 seconds) and a `WAREHOUSE`. `REFRESH_MODE` is `AUTO`, `FULL`, `INCREMENTAL` or `ADAPTIVE` (and `CUSTOM_INCREMENTAL`), and it cannot be changed with ALTER. `INCREMENTAL` fails at creation if the query does not support it. (https://docs.snowflake.com/en/sql-reference/sql/create-dynamic-table)
- MERGE with several source rows per target row is an error by default (`ERROR_ON_NONDETERMINISTIC_MERGE`). The source is planned to be aggregated or deduplicated first. (https://docs.snowflake.com/en/sql-reference/sql/merge)
- A masking policy return type must match the first argument type; `IS_ROLE_IN_SESSION` is the recommended role check. A table holds one row access policy at a time. (https://docs.snowflake.com/en/sql-reference/sql/create-masking-policy, https://docs.snowflake.com/en/sql-reference/sql/create-row-access-policy, https://docs.snowflake.com/en/sql-reference/sql/alter-table)
- Resource monitors are created by account administrators, do nothing until assigned, and offer `NOTIFY`, `SUSPEND` and `SUSPEND_IMMEDIATE` triggers. (https://docs.snowflake.com/en/sql-reference/sql/create-resource-monitor)
- Clones share storage. Unconsumed stream records in a clone are inaccessible and cloned tasks are suspended. Cloning an individual policy object is not supported, cloning a schema or database clones the policies in it, and a cloned table keeps its policy attachment, mapped to the cloned policy when the policy is in the same database. The proof script reads the policy references of the source and of the clone and records both. It was never run. Time Travel retention defaults to 1 day; more than 1 day needs a higher edition. (https://docs.snowflake.com/en/user-guide/object-clone, https://docs.snowflake.com/en/user-guide/data-time-travel)
- The JSON copy was not checked against the Snowflake documentation for VARIANT; it ran on DuckDB only.
- Clustering keys are described for very large tables, typically multiple terabytes, and automatic clustering uses credits. (https://docs.snowflake.com/en/user-guide/tables-clustering-keys)
- Role guidance: functional roles roll up to SYSADMIN, access roles hold object privileges, keep ACCOUNTADMIN out of automation, use future grants. (https://docs.snowflake.com/en/user-guide/security-access-control-considerations)

Choices:

- Reload safety. (a) Rely on COPY load metadata only: it expires after 64 days and FORCE bypasses it. (b) Chosen: two layers. COPY without FORCE is the first layer. The second layer is a MERGE into `CORE` on the synthbiz primary key, so a duplicate row in `RAW` cannot reach `CORE`. Tests show both layers, and show the failure when only layer one exists and FORCE is used.
- Change capture. (a) Full rebuild of `CORE` after each load. (b) Chosen: a stream on `RAW.journal_lines` and a MERGE task, so the work scales with the new batch. The stream on `RAW` is append-only, because COPY only inserts: a correction is a second row with the same `line_id`, handled by the dedup rule above. A standard stream on `CORE.journal_lines`, which the MERGE updates, is modeled to show the paired updates. No step in the flow deletes from `CORE`, so deletes are shown only by the Python model of the rule (a test deletes a row in a model table), and the documented difference from append-only (an append-only stream does not see deletes) is a model result, not a Snowflake result.
- Transforms. (a) Tasks only. (b) Chosen: tasks for the MERGE into `CORE`, one dynamic table for the monthly trial balance. This shows both models and keeps the choice visible: a dynamic table is declarative with a lag target, a task graph is explicit about order and failure.
- Dynamic table refresh mode. (a) `AUTO`. (b) Chosen: `INCREMENTAL`, so creation fails loudly if the query is not supported. If it fails on the real platform, the proof script retries with `AUTO` in a second step that runs only after the first failed, and records both results and the mode that `SHOW DYNAMIC TABLES` reports. The incremental claim stays unproven until the script runs against an account.
- Continuous loading. A pipe on an internal stage with `AUTO_INGEST = FALSE` is built (`sql/migrations/V004__journal_lines_pipe.sql`), written and linted only; calling the ingest REST API needs key pair setup and is outside v0.1. The external stage and the `AUTO_INGEST` pipe are in v0.2.
- Semi-structured data. A seeded JSON copy of one small table (`chart_of_accounts`, written by the harness from the synthbiz CSV) loads into a `VARIANT` column, read with `PARSE_JSON` and `LATERAL FLATTEN`. DuckDB has a JSON type and `unnest`, so the harness rewrites the three forms in `dialect.py` with a test per rule, and the query result is compared with the CSV rows. Built; run on DuckDB only. See [adr/0007-snowpark-and-json-copy.md](adr/0007-snowpark-and-json-copy.md).
- Operations SQL: in v0.2.
- Roles. `ACCOUNTADMIN` is used for the resource monitor, the run role with its account privileges, the warehouse (create it, attach the monitor, give it to the run role), the usage read and the teardown. The account privileges came from the privileges page named in [proof.md](proof.md) (read 2026-11-25). Whether that set is enough was not run. Every other step uses the run role, which is granted to `SYSADMIN` and never holds `ACCOUNTADMIN`. The role used per step is recorded in `results.json`.
- Local fake. (a) Snowpark local testing mode for everything. (b) Chosen: DuckDB for SQL, Snowpark local testing only for the Snowpark code. Local testing mode is documented as not supporting raw SQL through `session.sql`, so it cannot run the migrations. (https://docs.snowflake.com/en/developer-guide/snowpark/python/testing-locally, read 2026-11-25)
- Security (built). Roles, grants and policies are plain SQL files in `sql/security/`. The two policy bodies are written so DuckDB can run them through a macro (see Tests and ADR 0008). The mapping table `SECURITY.role_source_map` is created by `V011__security_mapping.sql`, because the migration runner is what builds the tables the tests use.
- Clustering. The key (`period`, `account_id`) on `CORE.journal_lines` is written in `sql/ops/clustering.sql` and explained in [cost.md](cost.md): the data is far below the sizes the documentation describes, and this does not show a speed gain.

## What the DuckDB fake can and cannot run

Pinned in pyproject (read from PyPI on 2026-11-25): duckdb 2.0.1, MIT; sqlglot 30.35.0, MIT. The "Local status" column says what ran locally where a row is marked built, and what is planned otherwise. [fake-limits.md](fake-limits.md) says which rows are built.

| Feature | Local status | How it is tested instead |
| --- | --- | --- |
| Tables, views, schemas, CREATE OR REPLACE, window functions, QUALIFY, aggregates | Ran locally on DuckDB after translation (built): schemas, tables, the star schema views, the dedup `QUALIFY` and the trial balance aggregate | Result checks against hand-derived values |
| MERGE | Ran locally on DuckDB (built): the task body of `V008__task_graph.sql` runs as written | Result checks against hand-derived values; no dialect rewrite was needed |
| Stages, file formats, COPY INTO | Modeled: the harness reads the files with DuckDB and applies the documented load-metadata rule (file name plus checksum, 64 day window, FORCE, LOAD_UNCERTAIN_FILES) with an injected clock | Unit and property tests of the model; the SQL text is parsed. The model is our reading of the docs, not Snowflake |
| `VARIANT`, `PARSE_JSON`, `LATERAL FLATTEN` | Ran locally on DuckDB after a rewrite to its JSON type and `unnest` (built); not run on Snowflake | Result compared with the CSV rows |
| Pipes | Not run | SQL text checked; "written, linted, not run yet" |
| Streams (append-only on `RAW`, standard on `CORE`) | Not run. A small Python model of the documented rules is built (`fake_stream.py`) and used by the merge, the tests and the benchmark; the dedup `QUALIFY` ran on DuckDB | SQL text checked; model tests are labeled as a model |
| Tasks, task graphs, `SYSTEM$STREAM_HAS_DATA`, schedules | Not run | The structural checker in `sqlcheck.py` is built: root has schedule, children have AFTER, no cycle, one root per graph, at most 1000 tasks and 100 parents or children per task (https://docs.snowflake.com/en/user-guide/tasks-graphs, read 2026-11-25), children resumed before their parent, and the task body parses; "written, linted, not run yet" |
| Dynamic tables | The query body ran as a view on DuckDB (built), and a Python function keeps a snapshot table in step by period. `TARGET_LAG`, `REFRESH_MODE` and refresh behavior not run | DDL checked for required clauses and lag at least 60 seconds |
| Masking and row access policies | Policy bodies ran on DuckDB as macros with a settable session role (built). Attaching and enforcement not run | Body logic tests; ALTER statements checked as text |
| Roles and grants | Not run | A grant model built from the SQL files is checked for least privilege rules |
| Resource monitor, warehouse settings | Not run | Text checks; "written, linted, not run yet" |
| Zero-copy clone, Time Travel (`AT`, `BEFORE`), UNDROP | Not run (DuckDB has neither) | The release functions build their statements through one tested function; text checks only. `UNDROP` is a statement in the plan of the proof script, not in `release.py` |
| Clustering keys | Key removed in translation | Text check; no performance claim |
| Snowpark stored procedure and UDF code | Ran only in Snowpark local testing mode with the DataFrame API (built); never registered or called on Snowflake | Registration SQL checked as text. Local testing mode lacks, per the docs read today: raw SQL strings, UDTFs and UDAFs, vectorized UDFs, built-in table functions, table stored procedures, file formats other than JSON and CSV, async operations |
| Anything on a real warehouse (credits, latency, refresh timing) | Not run | The proof script ([proof.md](proof.md)), run by hand by the repo owner. It was never run against an account |

Text checks use `sqlglot` with the Snowflake dialect. Every statement kind used here (STREAM, TASK, DYNAMIC TABLE, MASKING POLICY, PIPE, RESOURCE MONITOR and the rest) was tried with sqlglot 30.35.0. The result per kind is in [fake-limits.md](fake-limits.md). A statement that sqlglot returns as a generic command is covered in `sqlcheck.py` by a small structural check (required clauses by regex on normalized text) and a test per rule. No statement passes unchecked.

A free emulator: LocalStack publishes a Snowflake emulator image. As read on 2026-11-25, its Docker Hub page requires an auth token (`LOCALSTACK_AUTH_TOKEN`). LocalStack's licensing page describes paid and non-commercial plans, with no free Snowflake tier shown. It is not used. (https://hub.docker.com/r/localstack/snowflake, https://docs.localstack.cloud/aws/licensing/, https://localstack.cloud/pricing)

## Modules and typed public APIs (src/ledgersnow/)

Built: `schema.py`, `migrate.py`, `dialect.py`, `sqlcheck.py`, `fake_copy.py`, `fake_stream.py`, `warehouse.py`, `semi.py`, `policy.py`, `grants.py`, `release.py`, `credits.py`, `snow/` and `proof/`. Public functions are fully typed. `mypy --strict` runs on `src/`, `tests/`, `benchmarks/` and `demo/` together.

- `schema.py`: `@dataclass(frozen=True) class TableSpec(name: str, columns: tuple[str, ...], primary_key: tuple[str, ...])`; `TABLES: Mapping[str, TableSpec]` read from synthbiz; `def columns(table: str) -> list[str]`.
- `migrate.py`: `class MigrationError(ValueError)`; `@dataclass(frozen=True) class Migration(version: int, name: str, sql: str, checksum: str)`; `def load_migrations(folder: Path) -> list[Migration]` (gaps, duplicates and bad names raise); `def apply(conn: Connection, migrations: Sequence[Migration]) -> list[int]` (applies only new versions, raises if an applied checksum changed).
- `dialect.py`: `def to_duckdb(statement: str) -> str | None` (None means "skip, not runnable", with the reason in `SKIPPED: Mapping[str, str]`); each rewrite has a test.
- `sqlcheck.py`: `@dataclass(frozen=True) class Finding(file: str, statement_no: int, kind: str, message: str)`; `def check_file(path: Path) -> list[Finding]`; `def split_statements(text: str) -> list[str]` (handles `$$` bodies and quoted semicolons).
- `fake_copy.py`: `class CopyError(ValueError)`; `@dataclass(frozen=True) class StagedFile(name, path, checksum, staged_at)`; `@dataclass(frozen=True) class LoadRecord(table: str, file_name: str, checksum: str, loaded_at: datetime)`; `@dataclass(frozen=True) class CopyResult(files_loaded, files_skipped, files_uncertain, rows_loaded)`; `class FakeStage(folder)` with `put(source, *, now, name=None)` (writes through `write_plain`, so a link at the staged name is replaced, not followed) and `files()`; `def copy_into(conn, table: str, stage: FakeStage, pattern: str, *, force: bool = False, load_uncertain: bool = False, now: datetime, batch_id: str | None = None) -> CopyResult`; `def load_history(conn, table) -> list[LoadRecord]`.
- `fake_stream.py`: `class StreamError(ValueError)`; `@dataclass(frozen=True) class Change(action: str, is_update: bool, row: tuple[object, ...])`; `class FakeStream(source: str, append_only: bool, key: Sequence[str] = ())` with `read(conn) -> list[Change]`, `consume(conn) -> int`, `materialize(conn, target) -> int`, `advance(conn)`, `reset(conn)` and `columns(conn)`, modeling only the rules in the Design section. A standard stream needs key columns. State lives in `META.stream_<kind>_<length of schema>_<schema>_<table>` tables, so two sources never share a state table.
- `warehouse.py`: `@dataclass(frozen=True) class Batch(table, path, name, batch_id, stage, now, force=False)`; `class BatchResult`; `def load_batch(conn, batch: Batch) -> BatchResult`; `def split_journal_lines(source: Path, out: Path) -> list[Path]`; `def copy_to(conn, query: str, params: list[object], options: str, temp: Path) -> None` (one DuckDB `COPY` into a temporary file, used with `replace_into`); `def merge_core(conn, stream: FakeStream) -> int` (runs the MERGE from the task body in `V008__task_graph.sql`, one transaction, offset moves at commit); `def merge_accounts(conn) -> int`; `def build_mart(conn, *, full: bool = False) -> None` (refreshes `MART.trial_balance_snapshot`, the fake of the dynamic table, for the periods that changed). `split_journal_lines` writes each part to a temporary file in the output folder and renames it onto the target name, so a link at that name is replaced, not followed. The SQL files and `credits.toml` are found through `resources.py` and read with `read_text`.
- `resources.py`: `def data_dir() -> Path` returns `ledgersnow/data` inside an installed wheel (the wheel ships `sql/` and `credits.toml` there) and the repo folder in a source checkout. `tests/test_wheel.py` builds the wheel and reads both files from it. The result is a file system path, so a package imported from a zip file is not supported.
- `plainfile.py` (macOS and Linux only, because it uses `O_NOFOLLOW` and `O_NONBLOCK`): `def read_plain(path: Path, limit: int) -> bytes | None` opens the path once with `O_NOFOLLOW` and `O_NONBLOCK`, returns None for a symbolic link at the last path part or for anything `fstat` does not call a regular file, and reads at most `limit + 1` bytes. A device node or a pipe is opened (without blocking) before `fstat` refuses it. `def replace_into(target: Path, write: Callable[[Path], None]) -> None` lets `write` fill a new temporary file in the same folder, renames it onto `target` and removes the temporary file on failure. `def write_plain(path: Path, data: bytes) -> None` does this with `fill`, which creates the temporary file with `O_CREAT`, `O_EXCL` and `O_NOFOLLOW`. A linked folder higher up in the path is followed by all three.
- `policy.py`: `class PolicyError(ValueError)`; `def install_macros(conn: Connection, policy_sql: Path) -> list[str]` (creates DuckDB macros from the policy bodies in `sql/security/policies.sql`, so the SQL under test is the SQL that ships, and an `IS_ROLE_IN_SESSION` macro that reads `META.session_roles`; returns the macro names); `def with_session_roles(conn: Connection, roles: Sequence[str]) -> None` (replaces the session role set; a role name must be upper case letters, digits and `_`).
- `grants.py`: `class GrantError(ValueError)`; `@dataclass(frozen=True) class Grant(privilege: str, object_kind: str, object_name: str, role: str, with_grant_option: bool = False)`; `def parse_grants(text: str) -> list[Grant]` (one grant per privilege, with a `with_grant_option` flag, `GRANT ROLE a TO ROLE b` is privilege `ROLE`; other statements are skipped, REVOKE and unsupported forms raise); `def check_least_privilege(grants: Sequence[Grant], *, owner: str = "SYSADMIN", readers: Collection[str] = ..., loaders: Collection[str] = ...) -> list[str]` (sorted messages, empty when clean).
- `semi.py`: `class SemiError(ValueError)`; `def accounts_json(source: Path) -> str` (synthbiz CSV to one JSON array); `def parse_accounts(text: str) -> list[dict[str, str | None]]` (the checks listed in fake-limits.md); `def load_accounts_json(conn, text: str, *, name: str, now: datetime) -> int` (inserts with `sql/load/insert_accounts_json.sql`, returns the number of accounts); `def flatten_accounts(conn) -> list[tuple[str | None, ...]]` (reads `MART.chart_of_accounts_json_flat`, ordered by `account_id`).
- `snow/` (Snowpark code, handler functions with no Snowflake import at module level except `Session` type hints): `sp_reconcile.py` with `def reconcile(session: Session, period: str) -> str` (stored procedure handler; reads `CORE.journal_lines` for one period, merges one row into `META.reconcile_result`, returns a one line summary; raises `ReconcileError` for a period that is not `YYYY-MM`), and `udf_aging.py` with `def aging_bucket(days_past_due: int | None) -> str | None` (scalar UDF handler: `NOT_DUE` below 0, `0_30`, `31_60`, `61_90`, `91_PLUS`, None for None). `sql/snowpark/register.sql` creates both objects from stage files.
- `release.py`: `def release_statements(db: str, *, at_offset_seconds: int | None, clone_name: str) -> list[str]`; `def swap_statements(a: str, b: str) -> list[str]`.
- `proof/` (kept apart so that no test imports `snowflake.connector`; `run.py` loads it with `importlib.import_module` inside `connect_real`): `names.py` (`make_names(token) -> ProofNames`, `rename(sql, names) -> str`), `evidence.py` (`Scrubber`, `StepResult`, `write_evidence`), `plan.py` (`build_steps(names, data, snow_dir) -> list[Step]`, `prepare_data`, `teardown_statements`) and `run.py` (`def main(argv: Sequence[str], *, env=None, connect=connect_real, now=...) -> int`, `Runner` protocol, `read_config`). Tests give `main` a fake `connect`.

## Algorithm complexity

Built parts: the JSON text check and flatten (O(B) for B bytes of text, O(N) accounts), the reconcile handler (O(L) for L lines in the period), the COPY model, the MERGE, the trial balance, the migration runner, the task graph check and the statement splitter. The grant check is built too. N rows in a batch, T total rows in `CORE`, F staged files, R roles, G grants, S statements, K key values. COPY model: O(H) to read the load history of one table (H rows inside the 64 day window), O(F log F) to list the staged files, plus O(N) to read the matched files. MERGE on the key: O(N) with a hash join on `line_id`, memory O(K) in the fake. Full rebuild: O(T). Incremental merge: O(N), the point of the benchmark. Trial balance: one hash aggregate by (period, account_id), O(T) full or O(N) for the affected periods. Migration runner: O(M) for M files, one hash each. Grant check: O(G) to parse and build the role graph, O(R + G) reachability per role for inherited privileges, so O(R (R + G)) for all roles in the worst case (also the cycle test). Task graph check: O(S + edges) by topological sort. Statement splitter: one pass, O(characters).

## Tests

Built: the migration, dialect, SQL text, load, change capture, star schema, reload, incremental, stream, differential, regression, Snowpark, semi-structured and security items below. The release items are built as text tests. The v0.2 items have no tests yet. The proof script is tested in `tests/test_proof_*.py` and the demo in `tests/test_demo.py`. pytest runs with `-n 2` at most. Coverage target 90 percent lines on `src/`, with branch coverage on.

- Migrations: files load in order; a gap, a duplicate version, a bad file name and a changed checksum each raise a named error (exact `match` strings with `re.escape`); a version recorded as applied but missing from the folder raises; applying twice applies nothing the second time; a failure inside a migration (including a non-database error) rolls back; an empty folder returns an empty list.
- Dialect: one test per rewrite rule with a hand-written input and output; a property test that a statement with no rewrite keyword is unchanged and quoted text is never changed; a test that every migration either translates or appears in `SKIPPED` with a reason.
- SQL text checks: every `.sql` file under `sql/` passes `check_file`; negative cases for each structural rule (a task with no `WHEN` and a schedule on a child, a dynamic table with a lag below 60 seconds, a stream with no source, a policy with a mismatched return type); a statement split test with `;` inside quotes and `$$` bodies.
- Load (fake, built): first load loads all files; second load loads none and row counts stay equal; changing a file loads it again; `FORCE` doubles the rows in `RAW` and the `CORE` MERGE leaves `CORE` unchanged (the two-layer claim); a file older than 64 days with no load history is skipped, and loaded with `load_uncertain`; the clock is injected and set to realistic Unix times. A run against real synthbiz output (both CSV and Parquet), with row counts above zero and equal to the row counts of the generated dataset (the synthbiz manifest holds no per-table counts).
- Change capture: two rows with the same `line_id` in `RAW` (a correction) leave one row after the dedup `QUALIFY`, the one with the newest `_loaded_at`, then the largest `_file_name`, then the largest `_file_row_number` (one case per tie-break); an append-only model never returns a delete; a MERGE of batch N then batch N plus a corrected row gives the hand-derived `CORE` state; the model of a standard stream returns a delete and insert pair for a changed row (this is the model of the documented rule, since the flow has no step that deletes from `CORE`); the model of an append-only stream does not return deletes; consuming advances the offset and a second read is empty; two source rows with the same key in one batch are deduplicated before MERGE (the nondeterminism case).
- Semi-structured: the seeded JSON copy of `chart_of_accounts` flattens to the same rows as the CSV, with a row count above zero; an empty array gives zero rows; a text that is not JSON raises a named error.
- Ops SQL and the external stage: in v0.2, see above.
- Star schema and dynamic table body: trial balance totals match an independent pure Python sum over the CSV; debits equal credits for every period in clean data; an unbalanced line planted by the test shows up as a nonzero difference for its period (synthbiz v0.3.0 has no anomaly type that unbalances a period, so `labels.csv` cannot supply one); a five-entry hand-derived fixture.
- Snowpark: `reconcile` run in local testing mode on a small table gives the hand-derived summary and writes the result table (a second call keeps one row, a period with no lines gives zeros, a bad period raises and writes nothing; a property test compares it with plain Python sums); `aging_bucket` boundaries (0, 30, 31, 60, 61, 90, 91, None, negative); the registration SQL for both objects is text checked, and a test compares its handler names, file names and argument counts with the Python files. Tests that need local testing mode skip with a clear message if the extra is missing, unless the environment variable `CI` is set, where they fail. The local check installs the extra. `aging_bucket` was registered in local testing mode through a lambda that calls it, because `session.udf.register` rejects its `str | None` annotation (seen with 1.58.0); the function itself was not registered.
- Security: policy body macros: an analyst role sees the clear `created_by` value, any other role and the empty role set see the mask; the row access body returns true only for the mapped `source_type` values per role, and an unmapped role sees zero rows; the grant model: no role other than the owner role holds OWNERSHIP, no direct grants to `PUBLIC`, no `ALL PRIVILEGES`, every non-owner top level role has `USAGE` on `LEDGER_WH` and on no other warehouse, no non-owner role holds a grant with `GRANT OPTION`, the loader cannot read `MART`, readers cannot write anywhere (INSERT, UPDATE, DELETE, TRUNCATE, WRITE, MODIFY, OPERATE, MANAGE GRANTS, OWNERSHIP, ALL PRIVILEGES, any CREATE or APPLY privilege), a grant on a whole database counts as a grant on every schema, no role cycle. Attachment and enforcement are not run.
- Release script: statements are built by one tested function; the proof step that reads policy references on the clone is built by the same function; `AT (OFFSET => -n)` appears only with a clone and never in a statement that writes; a clone name that is not `[A-Z_][A-Z0-9_]{0,59}` is refused (narrower than `[A-Z0-9_]{1,60}`, because an unquoted identifier does not start with a digit); text checks on the output.
- Property tests (hypothesis): reload idempotence (any sequence of load, reload and corrected-file loads gives the same `CORE` as loading each final file once, under the stated conditions: no `FORCE`, and `CORE` merged on the primary key); incremental equals full (any split of `journal_lines` into ordered batches gives the same `fct_gl_line` and trial balance as one full load); masking invariants (the mask never equals the input unless the role is allowed or the input is the mask text itself; the mask has a fixed shape for any input text, including non-ASCII; an allowed role never changes a value); the statement splitter never raises on random text; `load_migrations` never raises anything other than `MigrationError` on random file names; the load model never loads a file twice without `FORCE` or a changed checksum.
- Differential test: one naive reference trial balance written in the test from the spec, compared with the SQL result on random small ledgers.
- Regression: golden row counts for seed 42 (small) with hand-derived totals beside them, not only a hash.

## Benchmark (built, benchmarks/run.py)

Question: how much work does a batch apply save over a full rebuild, on the DuckDB fake? Inputs: synthbiz seed 42, sizes small, medium and large, 12 and 36 months. The last period arrives as a new batch after the earlier ones are loaded. Baseline: delete `CORE.journal_lines`, reset the stream and rebuild `CORE` and the trial balance snapshot from all of `RAW`. Candidate: apply only the new batch with the stream model and MERGE. The script compares a hash of the sorted rows of both final tables and stops before printing any number if they differ. Metrics: rows read, rows written, median wall time of 5 runs, on this machine. The headline number is the ratio of input rows, which is an input size ratio by construction (rows in `RAW` over rows in the new batch). The ratio of the median wall time of the full rebuild to the median wall time of the incremental path is context: it varies from run to run, and in one recorded session the two timings were about equal for the medium set with 12 months. Rows read and written are counted from the tables, not taken from an engine counter.

What it shows: the merge logic touches N rows instead of T. What it does not show: Snowflake credits, micro-partition behavior, warehouse start time, or the cost of the stream and task machinery. The stream here is a Python offset. [benchmark.md](benchmark.md) says so in its first paragraph and prints the machine line, the commands and the table.

## README numbers

`scripts/reproduce_readme.py --check` recomputes the numbers in the README and fails if one differs, and `make check` runs it. It covers the row ratio of the benchmark and the migration list, the counts that the local demo prints, and the number of statements and steps in the dry run of the proof script. Timings are not checked: [benchmark.md](benchmark.md) records one session. Headline number: the ratio of the input rows of the full rebuild to the input rows of the incremental merge, for the seed 42 medium dataset with 12 months, labeled "DuckDB, this machine". The median wall time ratio is a second number that varies from run to run, so it is shown only as a record of one session.

## Cost note

No prices appear in this project. The cost note, in [cost.md](cost.md), is in credits and in settings. It lists warehouse size, `AUTO_SUSPEND = 60` seconds, `AUTO_RESUME`, a resource monitor with a credit quota and `NOTIFY`, `SUSPEND` and `SUSPEND_IMMEDIATE` triggers, serverless versus warehouse tasks, the minimum dynamic table lag of 60 seconds, and why small tables do not need a clustering key. Credit rates per warehouse size come from the Snowflake documentation, stored in `credits.toml` with the URL and the date read, and used only to turn warehouse seconds into an estimate in credits in the proof evidence (not an upper bound, because the 60 second minimum is applied once and Snowflake applies it per warehouse start). It leaves out the time between steps and the auto-suspend wait. Local runs report no credits.

## Demo (built, demo/)

`make demo` runs the whole local flow on seed 42 with no account: migrations on DuckDB, stage and COPY model, three monthly batches through the stream model and MERGE, a second COPY that loads nothing, a forced reload, the star schema, the Snowpark handlers in local testing mode (skipped with a note if the extra is missing), and the policy macros under three roles. It writes two static HTML reports, `out/demo/report.html` and `out/demo-planted/report.html`. The second one loads one more batch with a planted unbalanced entry and shows the difference in the trial balance. Each report has a status label per feature (ran locally, checked as text, written and not run yet), row counts, the trial balance, and the masked versus clear columns. The `:root` design token block is copied from the synthbiz demo. The page loads nothing from outside, and its tables sit in focusable scroll regions. `tests/test_demo.py` checks the counts against the generated files, the page structure and the escaping. Every page says "Synthetic data only".

## CI

The README says which checks ran locally. One workflow runs the same targets as `make check` (lint, types, dashes, sql, readme, test). pytest runs with `-n 2` and includes the benchmark in quick mode (equality only). The Python version is pinned in `.python-version`, which the Makefile reads. No job uses Snowflake credentials, and no test imports `snowflake.connector`: the tests of the proof script give it a fake connection.

## Planned order of work

1. (Built.) Scaffold, schema from synthbiz, numbered migrations, the DuckDB harness (`dialect.py`, `sqlcheck.py`), and the written list of what the fake cannot run.
2. (Built.) Load: stage, file formats, COPY model, reload safety, the pipe definition, property tests.
3. (Built.) Change capture: stream model, dedup rule, task graph, MERGE into `CORE`, the dynamic table, the small star schema, and the benchmark. A walking skeleton runs end to end at this step.
4. (Built.) Snowpark and semi-structured data: one stored procedure and one function with local testing mode tests, and the seeded JSON copy with `VARIANT`, `PARSE_JSON` and `LATERAL FLATTEN`.
5. (Built.) Security as code: roles, grants, one masking policy, one row access policy, tests.
6. (Built.) Cost and safe releases: resource monitor, warehouse settings, clustering note, the release functions with clone and Time Travel. The `PUT` of the two Snowpark handler files to `RAW.ledger_stage`, which `sql/snowpark/register.sql` needs, is in the proof script.
7. (Built.) The real-platform proof script with its dry-run tests, which `PUT` the handler files before they run the register SQL.
8. (Built.) The demo report, the README and the docs.

## Real-platform proof script (built, never run on an account)

`python -m ledgersnow.proof.run` reads credentials from environment variables only (account, user, a password or a private key path, role, region note), never from a file in the repo, and refuses to start if any is missing. It is run by hand by the repo owner. It is never run by tests or CI. [proof.md](proof.md) holds the commands, the variables, the step table, the evidence files and the expected values. The design in short:

1. Preflight: print the planned object names and stop unless `--yes` is given. Names are `LEDGERSNOW_PROOF_<8 random hex>` plus a suffix for the database, two clones, the warehouse, the resource monitor, the run role and the eight roles of the security files. Check that the current role is `ACCOUNTADMIN` and that no name with the prefix exists, and create nothing if a check fails. The script never grants `ACCOUNTADMIN` to the run role.
2. Under `ACCOUNTADMIN`, create a resource monitor (2 credit quota, `NOTIFY` at 50 percent, `SUSPEND` at 90, `SUSPEND_IMMEDIATE` at 100), a run role granted to `SYSADMIN` with the account privileges listed in [proof.md](proof.md), and the `XSMALL` warehouse from `sql/ops/warehouse.sql` with the monitor attached, then give the warehouse to the run role. Every later step uses the run role.
3. Create the database and run the migration files as text. `PUT` the synthbiz CSV and Parquet files to the internal stage, COPY INTO, a second COPY that loads no file, and a `FORCE` COPY that shows the duplicate rows in `RAW` while the MERGE protects `CORE`.
4. Load a second batch, call `EXECUTE TASK`, check the stream, refresh the dynamic table and record its refresh mode. The dynamic table is created with `INCREMENTAL`, and a second step creates it with `AUTO` only if the first failed.
5. `PUT` `sp_reconcile.py` and `udf_aging.py` to the internal stage, run `sql/snowpark/register.sql`, call the procedure and the function.
6. Create roles, grants and policies, then run the same query under each functional role with `USE ROLE`, and record clear versus masked values and row counts per role.
7. Read a demo table as of 10 seconds ago, clone the database, clone it as of 10 seconds ago, read the policy references of the masked table in the source and in the clone, drop the demo table and `UNDROP` it. Retention stays at the default of 1 day.
8. Every step runs inside its own try block. A failure (for example a feature the edition lacks) is recorded with the error text and the script goes on.
9. Evidence is written to `evidence/<UTC timestamp>/`: `results.json` (step name, role used, status, row counts, query text, result rows capped at 50, elapsed seconds), `warehouse_usage.json` and `screenshots.md`. Account name, user, region and local folders are replaced by placeholders before writing.
10. Teardown runs in a `finally` block: drop the databases, warehouse, resource monitor and roles, then `SHOW` queries prove they are gone, and the script prints what is left if anything is.

The proof script skips the JSON copy, which is a local harness file. The external stage and the ops queries are in v0.2. Serverless task credits (tasks with no warehouse) are not counted by the resource monitor, so the usage estimate the script records leaves them out: see [proof.md](proof.md).

The script has `--dry-run` (prints every statement, connects to nothing), which tests use, and the tests also run the whole flow against a fake connection.

## Repo layout

```
sql/migrations/        V001__*.sql and up
sql/load/              COPY, MERGE and JSON insert statements (copy_journal_lines.sql, copy_chart_of_accounts.sql, merge and insert files)
sql/snowpark/          register.sql
sql/security/          roles.sql, grants.sql, policies.sql
sql/ops/               resource_monitor.sql, warehouse.sql, clustering.sql
src/ledgersnow/        schema, migrate, dialect, sqlcheck, fake_copy, fake_stream, warehouse, semi, policy, grants, release, credits
src/ledgersnow/snow/   sp_reconcile.py, udf_aging.py
src/ledgersnow/proof/  run.py, evidence.py, names.py, plan.py
tests/                 unit, property, regression, differential
benchmarks/            run.py
demo/                  run_local.py, report.py
docs/                  spec.md, fake-limits.md, cost.md, benchmark.md, proof.md, adr/
scripts/               reproduce_readme.py
credits.toml  Makefile  pyproject.toml
LICENSE  README.md  DATA.md  THIRD_PARTY_NOTICES.md
```

## Decisions

See docs/adr. Options and sources for each choice are in the Design section above.

## Honest limits

- Nothing has run on Snowflake. Every feature marked "not run" is written and checked as text only.
- The COPY model and the stream model are our reading of the documentation. If Snowflake differs, the tests still pass. The proof script is the only check against an account, and it has not been run.
- DuckDB is not Snowflake. Types, functions, NULL and collation edge cases, and case rules for identifiers can differ. The translation list covers only what the migrations use.
- Snowpark local testing mode lacks the features listed in the fake table and cannot run raw SQL, so the procedure and function are tested through the DataFrame API only. They were never registered or called on Snowflake, and the register SQL is checked as text only.
- The `VARIANT` rewrites cover the forms the repo uses. The JSON copy ran on DuckDB `JSON`, not on a Snowflake `VARIANT` column.
- Policies are tested as logic, not as attached objects. Role behavior, `IS_ROLE_IN_SESSION` and role hierarchy are not run.
- Some features may need a higher Snowflake edition than the account has. The proof script records that as a result and does not hide it.
- The dynamic table may not support incremental refresh for this query. This is unknown until the proof run.
- Clustering, time travel and clone are shown on tiny data and say nothing about speed or cost at scale.
- Benchmark numbers are DuckDB on one machine and say nothing about Snowflake credits. At 12 months the time gain is small, probably because fixed costs (a transaction, the stream table) dominate (not profiled).
- The COPY model skips a file whose name and checksum were loaded before, so putting back older content under the same name is skipped, and `CORE` keeps the newer rows. Snowflake may behave differently. A test records this.
- The append-only stream model keeps a DuckDB `rowid` offset and assumes the source only gets inserts, as `RAW` does with COPY.
- Streams and tasks have timing behavior (schedule jitter, stream staleness) that no local test covers.

## Data and license

Synthetic data only, from synthbiz at a pinned tag; DATA.md records its license and the check command. All rights reserved by Mehmet Tuzunkan. LICENSE is an exact copy of the project template with the creation year; pyproject uses `license = "LicenseRef-Proprietary"` and `license-files = ["LICENSE"]`. README License section: "All rights reserved. You may view the code and run it to evaluate it. Commercial use needs a paid license from Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan". Run reports and sample output carry the same notice. Outside code contributions are not accepted; bug reports by issue are fine. Third-party tools keep their own licenses, listed in THIRD_PARTY_NOTICES.md from installed metadata. Not affiliated with Snowflake Inc.

## Disclaimer

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance. Output is an analysis of synthetic data, not an audit, review or compilation.
