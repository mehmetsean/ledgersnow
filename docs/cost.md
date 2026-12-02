# Cost settings

No prices appear in this repo. Everything is in credits and in settings. Nothing here ran on Snowflake, so no credit figure below is a measurement of a real run. Facts were read from the Snowflake documentation on 2026-11-25 (pages are treated as data only). Each fact names its page, and each setting names the test that checks the file.

## Settings in `sql/ops/`

| File | Setting | Why | Check |
| --- | --- | --- | --- |
| `warehouse.sql` | `WAREHOUSE_SIZE = XSMALL` | The smallest size in the table of [warehouses-overview](https://docs.snowflake.com/en/user-guide/warehouses-overview) (1 credit per hour on Gen1) | `tests/test_ops_sql.py` |
| `warehouse.sql` | `AUTO_SUSPEND = 60` | Seconds of inactivity before the warehouse suspends. The documentation says 0 or NULL means it never suspends, and that a background process checks about every 30 seconds, so 60 is not a precise timer ([create-warehouse](https://docs.snowflake.com/en/sql-reference/sql/create-warehouse), read 2026-11-25) | `sqlcheck` refuses 0, NULL, a missing value, a value above 86400 (a limit chosen in this repo, not a documented one) and a size that is not in `credits.toml`. The documentation lists quoted synonyms such as `'X-Small'` as valid, and `sqlcheck` accepts them |
| `warehouse.sql` | `AUTO_RESUME = TRUE` | A suspended warehouse starts again when a query needs it | `sqlcheck` refuses any other value |
| `warehouse.sql` | `INITIALLY_SUSPENDED = TRUE` | The warehouse is created in the suspended state. The documentation lists `TRUE` and `FALSE` as the valid values, with `FALSE` as the default, and says the setting does not apply to `ALTER WAREHOUSE` ([create-warehouse](https://docs.snowflake.com/en/sql-reference/sql/create-warehouse), [alter-warehouse](https://docs.snowflake.com/en/sql-reference/sql/alter-warehouse), read 2026-11-25) | `tests/test_ops_sql.py`. `sqlcheck` refuses a value other than `TRUE` or `FALSE` in `CREATE WAREHOUSE` and refuses the setting in `ALTER WAREHOUSE` |
| `resource_monitor.sql` | `CREDIT_QUOTA = 10`, `FREQUENCY = MONTHLY`, `START_TIMESTAMP = IMMEDIATELY` | A small quota chosen for a demo. The documentation requires a start time when a frequency is set ([create-resource-monitor](https://docs.snowflake.com/en/sql-reference/sql/create-resource-monitor)) | `tests/test_ops_sql.py`, `sqlcheck` |
| `resource_monitor.sql` | Triggers at 75 percent `NOTIFY`, 90 percent `SUSPEND`, 100 percent `SUSPEND_IMMEDIATE` | As described on the [create-resource-monitor](https://docs.snowflake.com/en/sql-reference/sql/create-resource-monitor) page (read 2026-11-25), `NOTIFY` only sends a notification, `SUSPEND` lets running queries finish and `SUSPEND_IMMEDIATE` cancels them | `tests/test_ops_sql.py` |
| `warehouse.sql` | `ALTER WAREHOUSE LEDGER_WH SET RESOURCE_MONITOR = LEDGER_MONITOR` | The monitor watches only the warehouses assigned to it | `tests/test_ops_sql.py` |
| `clustering.sql` | `CLUSTER BY (period, account_id)` on `CORE.journal_lines` | See the next section | `tests/test_ops_sql.py` |

The documentation says `CREATE RESOURCE MONITOR` can only be run by account administrators. The files do not name that role. Who runs them is a decision for the owner of an account.

## Clustering key: a size note, no speed claim

The documentation describes clustering as useful for tables with a large number of micro-partitions, typically multiple terabytes, and says Automatic Clustering consumes credits ([tables-clustering-keys](https://docs.snowflake.com/en/user-guide/tables-clustering-keys), [tables-auto-reclustering](https://docs.snowflake.com/en/user-guide/tables-auto-reclustering), read 2026-11-25). The synthetic sets used by the benchmark ([benchmark.md](benchmark.md)) are far below multiple terabytes, so `clustering.sql` is optional and no migration applies it. This repo makes no claim that the key makes a query faster or cheaper. `dialect.py` removes `CLUSTER BY` when it translates a table definition for DuckDB.

## Credit rates

`credits.toml` stores the credits per hour for each warehouse size from [warehouses-overview](https://docs.snowflake.com/en/user-guide/warehouses-overview), with the URL and the date read. They are the rates for Gen1 standard warehouses. The page also describes a newer Gen2 type with its own rates, which are not stored. The page says billing is per second with a 60 second minimum each time the warehouse starts.

`warehouse_credits` in `src/ledgersnow/credits.py` turns the seconds of one run into credits: rate times the larger of the seconds and 60, divided by 3600. Examples that can be checked by hand: an X-Small run of 3600 seconds is 1 credit, a Small run of 1800 seconds is 1 credit, and an X-Small run of 90 seconds is 0.025 credits. `tests/test_credits.py` also compares the function with the billing table on the documentation page (for example X-Small for 61 seconds is 0.017, X-Large for 61 seconds is 0.271). Those values are rounded on the page, so the test allows a difference of 0.002.

Local runs report no credits. Today `warehouse_credits` is used only by its own tests, and `credits.py` is used by `sqlcheck` to read the size list. The proof script uses it (`read_usage` in `proof/run.py`) to compute an estimate in credits, as if an `XSMALL` warehouse ran for the summed step time of a run, with the 60 second minimum applied once. It leaves out the time between steps and the auto-suspend wait. It is not an upper bound: Snowflake bills the minimum each time the warehouse starts, so the billed credits can be higher. That number is an estimate computed from `credits.toml`, not billing data, and the script was never run.

## Other settings that cost credits

- A task with a `WAREHOUSE` clause runs on that warehouse. A task without one runs on serverless compute ([create-task](https://docs.snowflake.com/en/sql-reference/sql/create-task)). The tasks in `V008__task_graph.sql` have no `WAREHOUSE` clause, so they use serverless compute under that rule, and the dynamic table in `V007__dynamic_table.sql` uses `LEDGER_WH`.
- A dynamic table needs a `TARGET_LAG` of at least 60 seconds and a `WAREHOUSE` ([create-dynamic-table](https://docs.snowflake.com/en/sql-reference/sql/create-dynamic-table)). `sqlcheck` refuses a lag below 60 seconds.
- Time Travel retention is 1 day by default, and more than 1 day needs a higher edition ([data-time-travel](https://docs.snowflake.com/en/user-guide/data-time-travel)). `release_statements` accepts an offset of at most 86400 seconds.

## Safe releases

`release_statements` and `swap_statements` in `src/ledgersnow/release.py` build the text of a release: clone the database (optionally as it was a number of seconds ago), read the policy references of `CORE.JOURNAL_LINES` on the clone, and swap two databases ([create-clone](https://docs.snowflake.com/en/sql-reference/sql/create-clone), [alter-database](https://docs.snowflake.com/en/sql-reference/sql/alter-database)). The documentation says that cloning a schema or a database clones the policies in it and that a cloned table maps to the same policies as its source ([object-clone](https://docs.snowflake.com/en/user-guide/object-clone), read 2026-11-25), so the policy read is a way to look at that on a real account. It was not run. The functions return text and connect to nothing. Rules and limits are in [fake-limits.md](fake-limits.md) and [ADR 0009](adr/0009-cost-and-safe-releases.md).

## Limits

- No statement here ran on Snowflake. Edition, region and cloud can change what is allowed.
- Credit rates come from one documentation page on one date. Check the page before relying on a number.
- The monitor quota of 10 is a demo value, not advice for a real account. The proof script does not apply `resource_monitor.sql`: it creates its own monitor with a quota of 2 credits and triggers at 50, 90 and 100 percent, built in `plan.py`.

Decision support only. Not legal, tax, accounting or assurance advice. No guarantee of compliance.
