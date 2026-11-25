# What the DuckDB fake can and cannot run

Nothing in this repo has run on Snowflake. Each row below says what kind of check is planned or built for a feature. The labels are: "ran locally" (code ran on this machine, on DuckDB for SQL that DuckDB can run), "checked as text" (a parser or a rule read the SQL and nothing executed it) and "written, linted, not run yet" (no local tool can run it).

The column "Built" says whether the row exists in the code today. Only the first row and the clustering row (rewrite only) are built. Every other row is planned, and the wording of its local status is a plan.

| Feature | Built | Local status | How it is tested instead |
| --- | --- | --- | --- |
| Schemas, tables with Snowflake types | yes | Ran locally on DuckDB after translation (`dialect.py`) | Column names and types compared with synthbiz, see `tests/test_sql_files.py` |
| Window functions, QUALIFY, aggregates, views | no | Planned to run locally on DuckDB after translation | Result checks against hand-derived values |
| MERGE | no | Planned to run locally (DuckDB supports MERGE INTO) | Result checks; dialect differences listed in `dialect.py` |
| Stages, file formats, COPY INTO | no | Planned to be modeled: the harness reads the files with DuckDB and applies the documented load-metadata rule with an injected clock | Unit and property tests of the model; the SQL text is checked. The model is our reading of the docs, not Snowflake |
| Pipes | no | Not run | SQL text checked; "written, linted, not run yet" |
| Streams (standard, append-only) | no | Not run. A small Python model of the documented rules is planned | SQL text checked; model tests are labeled as a model |
| Tasks, task graphs, `SYSTEM$STREAM_HAS_DATA`, schedules | no | Not run | A structural check of the DDL; "written, linted, not run yet" |
| Dynamic tables | no | The query body is planned to run as a view on DuckDB. `TARGET_LAG`, `REFRESH_MODE` and refresh behavior are not run | DDL checked for required clauses and a lag of at least 60 seconds |
| Masking and row access policies | no | Policy bodies are planned to run on DuckDB as macros with a settable session role. Attaching and enforcement are not run | Body logic tests; ALTER statements checked as text |
| Roles and grants | no | Not run | A grant model built from the SQL files is planned to be checked for least privilege rules |
| Resource monitor, warehouse settings | no | Not run | Text checks; "written, linted, not run yet" |
| Zero-copy clone, Time Travel (`AT`, `BEFORE`), UNDROP | no | Not run (DuckDB has neither) | The release script is planned to build its statements through one tested function; text checks only |
| Clustering keys | rewrite only | The key is removed in translation (`dialect.py`, tested with a hand-written statement) | Text check; no performance claim |
| Snowpark stored procedure and UDF code | no | Planned to run through Snowpark local testing mode with the DataFrame API only | Registration SQL checked as text |
| Anything on a real warehouse (credits, latency, refresh timing) | no | Not run | A proof script that the owner runs by hand is planned |

## What `dialect.py` does today

`to_duckdb(statement)` returns None for the statement kinds in `SKIPPED` (each has a reason), and otherwise applies these rewrites to code outside strings and comments, each with a test in `tests/test_dialect.py`:

- `NUMBER(p,0)` becomes `BIGINT` for p up to 18, and `DECIMAL(p,0)` above that. `NUMBER(p,s)` becomes `DECIMAL(p,s)`.
- `TIMESTAMP_NTZ` and `TIMESTAMP_NTZ(n)` become `TIMESTAMP`.
- A `PRIMARY KEY` clause is dropped, because Snowflake does not enforce it and DuckDB does. The fake follows Snowflake.
- A `CLUSTER BY (...)` clause is dropped.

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
| CREATE RESOURCE MONITOR | Command | Regex rule: `CREDIT_QUOTA` and at least one trigger |
| CREATE ROLE | Command | Regex rule: `CREATE ROLE name` |
| ALTER TASK | Command | Regex rule: `RESUME`, `SUSPEND`, `REFRESH` or a `SET`, `UNSET`, `MODIFY` form |
| ALTER TABLE ... POLICY | Command | Regex rule: the masking set and unset, row access add and drop forms |
| CREATE WAREHOUSE, STAGE, FILE FORMAT, TABLE, SCHEMA, GRANT, COPY | Parsed | Parse only |

A statement that sqlglot returns as a generic command and that no rule covers is reported as a finding, so no statement passes unchecked. The regex rules read normalized text (comments removed, upper case, single spaces). They check the clauses named above and nothing else: a statement can pass the rule and still fail on Snowflake.

## Cannot run locally

- Real stages, `PUT`, `COPY INTO` with load metadata, Snowpipe.
- Streams, tasks, task graphs and their timing.
- Dynamic table refresh and its refresh mode.
- Role hierarchy, `IS_ROLE_IN_SESSION`, policy attachment.
- Clone, Time Travel, UNDROP, clustering behavior.
- Credits, latency, warehouse start time.

A LocalStack Snowflake emulator is not used. The reason and the sources are in [spec.md](spec.md).
