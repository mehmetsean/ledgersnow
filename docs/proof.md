# Proof script

Nothing in this repo has run on Snowflake. The proof script is the one piece that is written to change that. It is run by the repo owner by hand, against an account the owner controls. It is never run by the tests or by CI, and it has not been run against any account yet. Every "not run" label in the other docs stays until a run produces evidence.

All data it loads is synthetic (seed 42, three months, from synthbiz, see [DATA.md](../DATA.md)).

## Check the plan without an account

```
.venv/bin/python -m ledgersnow.proof.run --dry-run --token 0A1B2C3D
```

This prints every statement, in order, and connects to nothing. It needs no environment variables. `--token` fixes the 8 hex digits that every created name carries, so two dry runs print the same text. Without `--token` a random token is used. `--no-parquet` drops the Parquet batch. Any other flag combination that makes no sense, such as `--dry-run --yes`, is a usage error.

`tests/test_proof_run.py` runs the dry run, a full run against a fake connection (every statement is recorded, nothing is sent anywhere), a failing step, a failed database step, an interrupted run (Ctrl-C, SIGTERM and SIGHUP), a signal during teardown, a dead connection with and without a reconnect, a failing teardown and a failing evidence write. `tests/test_proof_plan.py` checks the text of the plan against hand-written values.

## Run it

1. Install the project with the dev extra (it brings pyarrow for the Parquet batch) and the proof extra (the connector):

```
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev,proof]"
```

2. Set the environment variables in your shell. The script reads credentials from nowhere else, and it refuses to start if one is missing.

| Variable | Meaning |
| --- | --- |
| `LEDGERSNOW_ACCOUNT` | Account identifier, letters, digits, dot, dash, underscore |
| `LEDGERSNOW_USER` | User name |
| `LEDGERSNOW_ROLE` | Must be `ACCOUNTADMIN` |
| `LEDGERSNOW_REGION` | A note about the region, used only to scrub the evidence |
| `LEDGERSNOW_PASSWORD` | Password, or use a key file instead |
| `LEDGERSNOW_PRIVATE_KEY_PATH` | Path of a private key file, instead of a password |
| `LEDGERSNOW_PRIVATE_KEY_PASSPHRASE` | Optional, only with a key file |

Exactly one of `LEDGERSNOW_PASSWORD` and `LEDGERSNOW_PRIVATE_KEY_PATH` must be set.

3. Run it once without `--yes`. It prints the planned names and stops. Nothing is created.

```
.venv/bin/python -m ledgersnow.proof.run
```

4. Run it with `--yes`.

```
.venv/bin/python -m ledgersnow.proof.run --yes
```

It writes `evidence/` in the current folder, so run it from the repo folder. `--evidence-dir` picks another folder.

## What it does

Names are `LEDGERSNOW_PROOF_<8 hex>` plus a suffix, for one database, two clones, one warehouse, one resource monitor, one run role and eight roles that the security files create. Before it creates anything it checks that the current role is `ACCOUNTADMIN` and that no name with that prefix exists. The name check reads the rows that `SHOW ... LIKE` returns and keeps only names that start with the exact prefix, because `_` is a wildcard in `LIKE`. It also checks the evidence folder (see Evidence). If a check fails it stops and creates nothing.

| Step | Role | What it shows |
| --- | --- | --- |
| resource_monitor | ACCOUNTADMIN | A monitor with a 2 credit quota and triggers at 50 (notify), 90 (suspend) and 100 percent (suspend immediately) |
| run_role | ACCOUNTADMIN | A role for the run, granted to `SYSADMIN`, with the account privileges the later steps need |
| warehouse | ACCOUNTADMIN | `sql/ops/warehouse.sql` (XSMALL, auto-suspend 60 seconds, auto-resume, created suspended), the monitor attached, ownership moved to the run role |
| database | run role | The database exists and is in use |
| migrations | run role | Every migration file except V007 and V008, in order |
| dynamic_table_incremental | run role | The dynamic table with `REFRESH_MODE = INCREMENTAL`, as shipped |
| dynamic_table_auto | run role | Runs only if the step above failed: the same table with `REFRESH_MODE = AUTO` |
| task_graph | run role | V008: the root task, the merge task and their resume statements |
| load_first_batch | run role | `PUT`, COPY of the chart of accounts and the first month, a second COPY that loads no file, a `FORCE` COPY that duplicates the rows in `RAW` |
| load_second_batch | run role | The second month through the same COPY statement |
| load_parquet_batch | run role | The third month as a Parquet file |
| change_capture | run role | `EXECUTE TASK`, the stream before and after, the row counts of `CORE`, a dynamic table refresh and its refresh mode |
| snowpark | run role | The two handler files put on the stage, `sql/snowpark/register.sql`, a call of the procedure and the function |
| security | run role | The roles, grants and policies, then one query under each functional role. Each role switch is followed by `USE SECONDARY ROLES NONE`, so only the primary role counts for the masking and row policies. The loader role has no grant on `MART`, so it reads `CORE.journal_lines`; the analyst and viewer roles read `MART.FCT_GL_LINE` |
| time_travel | run role | A small table, a read as of 10 seconds ago, a clone as of 10 seconds ago and its row count |
| clone_policies | run role | A clone of the database, policy references on the source and on the clone, the row count of the clone |
| undrop | run role | `DROP TABLE`, then `UNDROP TABLE`, then the row count |

The script sends `USE SECONDARY ROLES NONE` right after every `USE ROLE`: at the start of every step, after each of the four role switches inside the security step (three functional roles, then back to the run role), in the usage read and in the teardown. One helper (`role_statements` in `plan.py`, `use_role` in `run.py`) sends the pair, and a test fails if `USE ROLE` appears anywhere else in the modules of the proof package or in any file under `sql/`. The dry run prints every pair, also the one before the usage query and the one before the teardown drops. Of these pairs, the statement numbers of the README count only the four inside the security step. The pair at the start of each step, the pair of the usage read and the pair of the teardown are left out. If the role switch or the reset fails in the teardown, the drops still run, the error is recorded, and the teardown runs again on a new connection (see Teardown). The exit code then comes from the second teardown: 2 when it also has an error or finds an object left, or when the new connection fails. If the role switch or the reset fails in the usage read, the usage query is not sent, the usage file says `not readable`, and the run goes on to the teardown.

The statements come from the files in `sql/`, with the development names replaced by the run names in one pass (`names.py`). The statements that are not in those files (the monitor, the run role, the counts) are in `plan.py`.

Each step runs in its own try block. A statement that fails stops its step, is recorded with its error text as the last statement of the step, and the script goes on with the next step. The step `dynamic_table_auto` is recorded as skipped when the incremental table was created. If the step `database` fails, every later step is recorded as skipped and none of them runs, so none of the waits run either.

The script waits with `SELECT SYSTEM$WAIT(n)` in two places: 60 seconds after `EXECUTE TASK`, and 20 seconds between two inserts in the Time Travel part. The Time Travel read goes back 10 seconds, so it needs at least that much time between the two inserts.

## Teardown

A `finally` block runs after the steps. It runs after a failed step, after Ctrl-C, and after SIGTERM and SIGHUP, which the script turns into the same interrupt. As `ACCOUNTADMIN` it drops the three databases (dropping a database drops its tasks), the warehouse, the monitor and the roles (the run role last), and then runs `SHOW` queries for the prefix. Signals that arrive during the teardown are ignored until it ends.

If the teardown has an error or finds an object left, for example because the connection died, the script opens one new connection and runs the whole teardown again (the drops use `IF EXISTS`). When the new connection opens, the evidence holds both a `teardown` step and a `teardown_retry` step, and only the second one decides the exit code. When it does not open, the evidence holds only the `teardown` step. If the new connection fails, or the second teardown also has an error or still finds an object, the script prints a `left behind` line for each object it found, for each check it could not run and for a failed reconnect (there is no such line when only a statement failed), then every drop statement in order under `drop by hand as ACCOUNTADMIN`, and exits with code 2.

What the teardown does not cover: SIGKILL, a crash of the Python process, a power or network loss that also stops the script, and a stop before the connection exists (nothing is created by then). For those, run the drop statements by hand with the names printed at the start of the run, or from `--dry-run` with the same token.

Exit codes: 0 when the last teardown was clean, the run was not interrupted and the evidence was written (a dry run that prints the plan also gives 0), 1 for a usage error (an unknown flag included), missing variables, a run without `--yes`, a failed first connection, a failed preflight, an evidence folder that cannot be used (each of these stops before anything is created) or a failed evidence write after a clean teardown in a run that was not interrupted, 2 when the last teardown had an error or found an object left, or when the new connection for the second teardown failed, 130 when the run was interrupted (Ctrl-C, SIGTERM or SIGHUP) and the last teardown was clean, also when the evidence could not be written. The last teardown is the second one when there was a retry. Code 2 comes before 130 and before a failed evidence write. An interrupted run still runs the teardown, prints the `left behind` and `drop by hand` lines when they apply, and writes `interrupted` and `left_behind` to `results.json`.

## Evidence

Evidence goes to `evidence/<UTC timestamp>/`. The folder is in `.gitignore`. The script writes the files to a temporary folder first and moves it into place, refuses to overwrite an existing folder and refuses a linked evidence folder. A linked parent folder is allowed. The evidence folder and its name are checked before the script creates anything on the account, so a bad folder never costs the evidence of a finished run. The files are created with mode 0600 and `O_EXCL`.

| File | Content |
| --- | --- |
| `results.json` | Per step: name, role, status, elapsed seconds, error text, and per statement the text, the row count and at most 50 rows. The top level holds the expected journal line count of each period, derived from the generated files, `interrupted` (true when a stop signal ended the run early) and `left_behind` (the objects the teardown could not remove, empty when it was clean) |
| `warehouse_usage.json` | An estimate in credits computed from the summed step time of the run and `credits.toml`, with the 60 second minimum applied once (this is an estimate computed here, not an upper bound and not billing data. It leaves out the time between steps and the auto-suspend wait. Snowflake bills the minimum each time the warehouse starts, so the billed credits can be higher; serverless task credits, from tasks that name no warehouse, are outside the resource monitor and outside this estimate), and the credits read from `SNOWFLAKE.ACCOUNT_USAGE` if the role can read the view |
| `screenshots.md` | Seven screens to capture by hand in the Snowflake web interface |

The account, user, region, password, key path, home folder and the two local data folders are replaced by placeholders (`<ACCOUNT>`, `<USER>`, `<REGION>`, `<SECRET>`, `<KEY_PATH>`, `<HOME>`, `<DATA_DIR>`, `<PACKAGE_DIR>`) before anything is written. If a value survives the replacement the script refuses to write. A value shorter than 2 characters, or one with no letter or digit (a home folder of `/`, for example), is not scrubbed. The labels are put in with one pass, so a user named `account` does not change a placeholder. The scrub is a text match: a value that is changed by the server (for example a lower case user name shown in upper case) is matched without regard to case, but any other change is not matched. Read the files before you share them.

## What a result should look like

These are expectations from the local model and from the SQL, not observed results. If an observed value differs, the difference is the finding.

- `raw_rows_after_first_copy` equals the first value in `expected_journal_lines`. The second COPY loads no file. After the `FORCE` COPY the row count is twice as large and `distinct_lines` is unchanged.
- After `EXECUTE TASK` and the wait, `core_rows` equals `core_distinct_lines`, and equals the sum of the expected counts of the months that were loaded. If the task did not run, that is a finding.
- `has_data_before` can be false, because the root task also runs on its own schedule every minute.
- The trial balance has equal `debit_cents` and `credit_cents`, because the synthetic data is clean.
- Under the loader role (queried on `CORE.journal_lines`, not on the mart) the query sees all rows and every `created_by` is masked. Under the analyst role it sees all rows and none is masked. Under the viewer role it sees only the source types that role is mapped to, and every value is masked. The owner role is not in the map, so after the policies are attached it is expected to see no rows. See [fake-limits.md](fake-limits.md).
- `rows_10_seconds_ago` is 1 and `rows_now` is 2. After `UNDROP` the table has 2 rows again.

## Privileges

The account privileges granted to the run role are `CREATE DATABASE`, `CREATE ROLE`, `EXECUTE TASK`, `EXECUTE MANAGED TASK`, `APPLY MASKING POLICY` and `APPLY ROW ACCESS POLICY`. The documentation page https://docs.snowflake.com/en/user-guide/security-access-control-privileges (read 2026-11-25) lists each of them as a global privilege. `EXECUTE MANAGED TASK` is there because the tasks in `V008__task_graph.sql` name no warehouse. The page says `CREATE DATABASE` must be granted by the `ACCOUNTADMIN` role, and the script grants it as `ACCOUNTADMIN`. Whether this set is enough for every statement was not run. A missing privilege shows up as an error in the step that needs it.

## Limits

- Nothing here ran on Snowflake yet. The script, the plan and the expectations above are checked against a fake connection and against the text rules in `sqlcheck.py`.
- The script does not create the storage integration, the external stage or the `AUTO_INGEST` pipe, and does not run the ops SQL or the JSON copy. The storage integration, the external stage, the `AUTO_INGEST` pipe and the ops SQL are planned for v0.2 in [spec.md](spec.md).
- Serverless task credits are not counted. The tasks in `V008__task_graph.sql` name no warehouse, so they use serverless compute, which the resource monitor does not cap and the estimate does not include. The run is short, but this spend is not limited by the script.
- The monitor in `sql/ops/resource_monitor.sql` (10 credits, 75, 90 and 100 percent) is not the one the proof creates. The proof monitor is smaller and is built in `plan.py`. The shipped file is not applied by this script.
- Some of these features may need an edition that the account does not have. The script records the error and goes on.
- The Time Travel read uses a table made for the purpose. The tables with data are not read as of an earlier time.
- The clone and the policy references show what happens to the policies on this account. They say nothing about other accounts or editions.
- `ACCOUNT_USAGE` views can lag behind a run, so the usage file can be empty.
- Credits and timing from a run on a small account say nothing about larger data.

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance. Synthetic data only. All rights reserved by Mehmet Tuzunkan: https://www.linkedin.com/in/mstuzunkan
