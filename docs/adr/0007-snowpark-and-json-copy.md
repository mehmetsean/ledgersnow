# 0007 Snowpark handlers and the JSON copy

## Problem

The repo needs one Snowpark Python stored procedure, one Python function and one semi-structured table, and each needs a check that runs without a Snowflake account.

## Constraints

- Nothing runs on Snowflake here.
- The migration runner works on DuckDB, which has no Snowpark and no `VARIANT` type.
- Snowpark local testing mode runs the DataFrame API only. It does not run raw SQL strings through `session.sql` (see the spec for the list of what it lacks).

## Options

1. Write the handlers with `session.sql` and test them on DuckDB. The SQL would be ours, not the Snowpark API, so the handler code that ships would not be the code under test.
2. Write the handlers with the DataFrame API and test them in local testing mode. The code that ships is the code that runs in the test. The register SQL is checked as text only.
3. Test the handlers as plain Python with fakes for the session. The code that ships would not be the code under test.

For the JSON copy:

1. Rewrite the three Snowflake forms (`VARIANT`, `PARSE_JSON`, `LATERAL FLATTEN` with the `:` path) into DuckDB `JSON`, `json()`, `UNNEST` and `json_extract_string`, and run the shipped SQL.
2. Write a separate DuckDB version of the SQL. Two files could drift, and the Snowflake file would be untested.

## Chosen design

Snowpark option 2 and JSON option 1.

`snow/sp_reconcile.py` reads `CORE.journal_lines` for one period with the DataFrame API, sums the debit and credit cents, and merges one row per period into `META.reconcile_result` (a merge, so a rerun updates the row and never adds a second one). `snow/udf_aging.py` maps days past due to a fixed bucket label. Both handlers import Snowpark inside the function or under `TYPE_CHECKING`, so the aging handler and the period check run as plain Python.

`sql/snowpark/register.sql` creates both objects from handler files on the internal stage. It is checked as text by a rule in `sqlcheck.py`, and a test compares the handler names, file names and argument counts in it with the Python files.

The JSON copy is one `VARIANT` row per file, holding an array of account objects. `semi.py` writes the JSON text from the synthbiz CSV, checks it (valid JSON, no duplicate keys, the exact columns, text or null values, a size cap), and inserts it with the SQL in `sql/load/insert_accounts_json.sql`. The view in `V010__chart_of_accounts_json.sql` reads it with `LATERAL FLATTEN`. `dialect.py` has one rewrite per form, each with a test, and a test runs the rewritten SQL on DuckDB.

## Complexity

N accounts, B bytes of JSON. Parsing and checking the text: O(B). Flatten: O(N). The reconcile handler reads the lines of one period once: O(L) for L lines in that period.

## Consequences

- `register.sql` imports the two handler files from `RAW.ledger_stage`, and nothing in the repo uploads them yet. The `PUT` is planned for the release script and the proof script.
- The handlers ran only in Snowpark local testing mode. They were never registered or called on Snowflake, and the register SQL is checked as text only.
- Local testing mode returns sums as floating point numbers, so the handler converts them to integers. Very large sums are not exact in that mode, and no test covers them.
- The `VARIANT` and `FLATTEN` rewrites cover the forms used in this repo and not the general Snowflake syntax. The path rewrite takes one unquoted name after the colon. Nested, indexed and quoted paths, and other `FLATTEN` forms, raise `DialectError`.
- The JSON copy ran on DuckDB `JSON` only. How Snowflake loads, stores or flattens it was not run.
