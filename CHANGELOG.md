# Changelog

## Unreleased

## 0.1.0 (2026-12-05)

- Scaffold: pinned stack, license fields, local check, workflow.
- Table and column names read from synthbiz at tag v0.3.0.
- SQL splitter and text checks, with structural rules for the statement kinds that sqlglot returns as generic commands.
- Rewrites that turn Snowflake DDL into DuckDB DDL, and a list of statement kinds that are skipped.
- Migration runner on DuckDB with a meta table and a refusal when an applied file changed.
- Migrations V001 (schemas and RAW landing tables) and V002 (CORE tables).
- Migrations V003 (stage and two named file formats) and V004 (a pipe definition, written and not run).
- Model of stages and COPY INTO with load metadata: 64 day window, force, uncertain files, one transaction per call, column checks for CSV and Parquet, and reload property tests.
- The `sql/load/copy_journal_lines.sql` COPY statements, checked as text.
- Change capture: stream model, migrations V005 to V008 (streams, star schema views, dynamic table, task graph), the MERGE into `CORE` with the dedup rule, a trial balance snapshot, and task graph rules in the SQL text check.
- `scripts/reproduce_readme.py --check`, run by `make check`, recomputes the row ratios and the migration list shown in the README and docs/benchmark.md.
- Benchmark of a full rebuild against the incremental merge, with an equality check before any number is printed.
- Snowpark Python procedure and function (local testing mode only), migrations V009 and V010, the JSON copy of the chart of accounts with rewrites for `VARIANT`, `PARSE_JSON` and `LATERAL FLATTEN`, and a text rule for Python routine registration.
- Security as code: role, grant and policy SQL files in `sql/security/`, migration V011 (role to source type map), `grants.py` (grant model and least privilege rules), `policy.py` (policy bodies run on DuckDB as macros under a settable role set), a `GRANT` text rule in the SQL check, and ADR 0008. Nothing was run on Snowflake.
- Cost and safe releases: `sql/ops/` (resource monitor, warehouse, optional clustering key), `release.py` (clone and swap statements with name and offset checks), `credits.toml` and `credits.py`, text rules for resource monitors, warehouses and clones (including a refusal of `AT` and `BEFORE` in a statement that writes), docs/cost.md and ADR 0009. Nothing was run on Snowflake.
- Proof script (`src/ledgersnow/proof/`): names from one random token, a plan built from the shipped SQL, per-step try blocks, teardown in a `finally` block, scrubbed evidence, a `--dry-run` mode, environment-only credentials and a `--yes` preflight. Tested with a fake connection. The script was never run against an account. Also `sql/load/copy_chart_of_accounts.sql`, the optional `proof` extra with the pinned connector, docs/proof.md and ADR 0010.
- Local demo: `make demo` writes two HTML reports (one with a planted unbalanced entry) with a status label per feature.
- README rewritten, `scripts/reproduce_readme.py` also checks the demo and proof numbers, and the docs no longer call built parts planned.
- Fixes: bare `CREATE` and `APPLY` count as write privileges, the empty period message of the reconcile procedure, `v:a:b` is refused by the dialect rewrite, the dynamic table uses the warehouse name `LEDGER_WH`, and `reproduce_readme.py` can use a scratch folder from an environment variable.
- Proof plan: every role switch in the security step is followed by `USE SECONDARY ROLES NONE`, and the loader role reads `CORE.journal_lines` because it has no grant on `MART`.
- Proof run: an interrupt (Ctrl-C, SIGTERM, SIGHUP) still prints the left-behind and drop-by-hand lines, exits 130 or 2, and writes `interrupted` and `left_behind` to `results.json`. A usage error exits 1.
- SQL text check: a statement must start with a known keyword, so stray text after a semicolon is a finding.
- Docs: the time ratio range is gone from the README and the benchmark file, the external stage and the ops queries moved to a v0.2 section of the spec, and serverless task credits are named as outside the monitor and the bound.
- Proof run: one helper sends `USE SECONDARY ROLES NONE` after every `USE ROLE`, so the teardown and the usage read are covered too, and an interrupted run whose evidence write fails exits 130 when the teardown was clean. The dry run prints the pair before the usage query and before the teardown drops as well.
- Acceptance fixes: the proof script sends USE SECONDARY ROLES NONE after each step role, the release step is three steps (17 steps, 190 statements), the headline 10.7 is named an input size ratio, the left-behind lines print before the evidence is saved, and sqlcheck reads a dollar quote only at a token start and refuses ACCOUNTADMIN and PUBLIC grant targets.
- A CodeQL workflow on push, pull request and manual runs, whose job is skipped while the repo is private. The Dependabot file waits for the public switch.
- Fixes to file handling, the credit estimate, wheel data and stream state names: `FakeStage.put`, `load_migrations`, `install_macros`, `check_file` and `accounts_json` read input through `read_plain`, which refuses a symbolic link and any file that is not regular; `FakeStage.put`, `split_journal_lines` and the proof upload folder write to a temporary file and rename it onto the target name; the proof usage number is called an estimate (the 60 second minimum is billed per warehouse start); the SQL files and `credits.toml` ship inside the wheel and are found through `importlib.resources`; and stream state table names no longer collide.
