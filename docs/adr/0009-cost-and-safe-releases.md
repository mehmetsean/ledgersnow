# 0009 Cost settings and safe releases

## Problem

A demo warehouse can run up credits if it never suspends, and a release that edits the live database can lose data or leave policies behind. The cost settings and the release steps should be reviewable text, and the rules about them should be tested without a Snowflake account.

## Constraints

- Nothing runs on Snowflake here. DuckDB has no resource monitors, warehouses, clones or Time Travel.
- sqlglot returns a generic command for some of these statements, so a rule has to read the text (see [fake-limits.md](../fake-limits.md)).
- A database name is pasted into SQL, so a name from outside must not be able to add a second statement.
- No prices in the repo. Credit rates come from the documentation page with a URL and a date.

## Options

1. Write the SQL by hand in a release note and trust it. It needs no code, but nothing stops a typo or a name with a semicolon.
2. Build each statement in one function that checks every name and offset, and check the output again with the same text rules that check the SQL files. A wrong shape fails a test before any account sees it.
3. Use a deployment tool that talks to the account. It cannot be tested here.
4. Store credit rates in code. A rate change then needs a code change and carries no source. A TOML file with the URL and the date keeps the source next to the number.

## Chosen design

Options 2 and 4.

- `sql/ops/` holds the resource monitor, the warehouse and an optional clustering key. `sqlcheck.py` has rules for `CREATE RESOURCE MONITOR`, `CREATE WAREHOUSE`, `ALTER WAREHOUSE`, `CREATE DATABASE` and `ALTER DATABASE`, each with negative tests.
- `release_statements` returns the clone statement, a `USE SCHEMA` on the information schema of the clone and a policy reference read. `swap_statements` returns one `ALTER DATABASE ... SWAP WITH ...`. Names must match `[A-Z_][A-Z0-9_]{0,59}`, and an offset is a whole number from 1 to 86400 seconds. A name on the documented reserved keyword list ([reserved-keywords](https://docs.snowflake.com/en/sql-reference/reserved-keywords), read 2026-11-25) or a keyword of the sqlglot Snowflake tokenizer is refused too. Everything else raises `ReleaseError`.
- The name rule is narrower than `[A-Z0-9_]{1,60}`: an unquoted identifier starts with a letter or an underscore ([identifiers-syntax](https://docs.snowflake.com/en/sql-reference/identifiers-syntax), read 2026-11-25), so a leading digit is refused here.
- A `sqlcheck` rule refuses an `AT` or `BEFORE` clause in an `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `COPY` or `TRUNCATE`, and in any `CREATE` that is not written as `CREATE ... name CLONE name`, so a `CREATE TABLE AS SELECT`, a `CREATE VIEW` or an `INSERT ... SELECT` with such a clause is refused. A plain `SELECT` is allowed. The clone rule for a database also caps the offset at 86400 seconds and refuses `OR REPLACE`.
- The clone statement has no `OR REPLACE`, so an existing clone is not replaced by accident.
- `credits.toml` holds the rates, the URL, the date and the 60 second minimum. `warehouse_credits` is a small function over it.

## Complexity

Every function does a fixed number of regex matches on short strings, O(n) in the length of the name. The credit helper is O(1) after the file is read.

## Consequences

- A passing test shows the text has the shape the documentation describes, as we read it. It does not show that an account accepts the statements.
- The clone statement copies the database as a whole. Whether the clone contains everything a release needs (stages, tasks that stay suspended, streams) was not run, and the documentation read for this repo lists limits that this code does not model.
- The clustering file is optional and not applied by any migration. This repo makes no claim about speed or cost from it.
- Credit rates are for Gen1 standard warehouses and were read on one date.
- `release.py` has no `UNDROP`. The proof script runs `DROP TABLE` and `UNDROP TABLE` on a demo table. It was never run.
