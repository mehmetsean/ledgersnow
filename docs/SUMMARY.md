# ledgersnow in two minutes

## What it solves

Snowflake has its own objects (stages, COPY INTO with load history, streams, tasks, dynamic tables, masking and row access policies, resource monitors, clones). Testing SQL for them usually needs a paid account. This repo builds a small finance ledger load for Snowflake and tests as much of it as possible on a laptop, with DuckDB standing in for Snowflake. Each feature carries a plain label: ran locally, checked as text, or written and not run yet. Nothing in the repo has run on Snowflake, and the README says so in its first lines.

## How it works

- Eleven numbered SQL migrations in `sql/migrations/`, applied by a small runner that records a checksum per file and refuses a file that changed after it was applied.
- A rewrite step turns the Snowflake DDL into DuckDB DDL so the tables, views, MERGE and trial balance can run locally.
- Python models of COPY INTO load history and of streams, so reload safety can be tested: a forced reload duplicates rows in `RAW`, and the MERGE into `CORE` keeps one row per `line_id`.
- A SQL text checker (sqlglot plus rules) reads every file under `sql/` and flags problems such as a task graph with a cycle or a grant to ACCOUNTADMIN or PUBLIC.
- Security as code: roles, grants, a masking policy and a row access policy. The policy bodies run on DuckDB as macros.
- One Snowpark procedure and one function, tested in Snowpark local testing mode.
- A proof script for a real account. It prints its full plan with `--dry-run`, and it has never been run against an account.

All data is synthetic, made by synthbiz at a pinned commit (see [DATA.md](../DATA.md)).

## How to run it

You need uv, git, perl and Python 3.12.

```
make setup
make check
make demo
.venv/bin/python -m ledgersnow.proof.run --dry-run
```

`make check` runs ruff, mypy in strict mode, a dash check, the SQL text check, a script that recomputes the numbers in the README, and pytest with branch coverage (90 percent minimum). `make demo` writes two HTML reports under `out/`, one of them with a planted out of balance entry.

## What it shows

- A full rebuild of `CORE` reads 10.7 times as many input rows as the incremental merge on the medium synthetic set with 12 months. This is a row count ratio by construction, not a speed result, and `make check` recomputes it.
- The demo loads 304 journal lines in three batches. A second COPY loads nothing, and after a forced reload `CORE` still holds 304 rows.
- The `created_by` column as three roles see it (loader, analyst, viewer), through the masking policy run as a DuckDB macro.

On 2026-12-09 every README command and `make check` were run again on a Linux machine and all of them passed. The repo makes no claim about Snowflake speed, cost or behavior that was not run. The limits are listed in the README and in [docs/fake-limits.md](fake-limits.md).
