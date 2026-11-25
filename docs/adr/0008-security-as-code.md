# 0008 Security as code

## Problem

A ledger has people who may see who posted an entry and people who may not, and a loader that must write without reading the reporting layer. The roles, the grants and the two policies should be reviewable files, and the rules about them should be tested without a Snowflake account.

## Constraints

- Nothing runs on Snowflake here. Role hierarchy, `IS_ROLE_IN_SESSION`, policy attachment and enforcement cannot be run.
- DuckDB has no policies and no roles.
- A masking policy return type must match the first argument type, and a table holds one row access policy (sources in the spec).
- A MERGE into a table with a row access policy only sees the rows the policy allows, so the loader role must be allowed every row it merges.

## Options

1. Write SQL files and only check them as text. Cheap, but the policy logic is never executed.
2. Write the policy bodies so that DuckDB can run them as macros, and read the macros from the SQL file that ships. The logic runs, and the tested text is the shipped text.
3. Re-implement the policy logic in Python and test that. The tested code is not the shipped code, so a mistake in the SQL stays hidden.
4. Test the grants by running them against a real account. Not possible here.

## Chosen design

Option 2 for the policies, plus a grant model for the roles.

- Access roles hold object privileges (`LEDGER_RAW_WRITE`, `LEDGER_CORE_WRITE`, `LEDGER_CORE_READ`, `LEDGER_MART_READ`, `LEDGER_WH_USE`). Functional roles (`LEDGER_LOADER`, `LEDGER_ANALYST`, `LEDGER_VIEWER`) are built from access roles and roll up to `SYSADMIN`. Grants use `ALL` and `FUTURE` forms. `ACCOUNTADMIN` is not named in any file. The files use the database name `LEDGERSNOW_DEV`.
- `parse_grants` reads the files into `Grant` rows, one per privilege. `check_least_privilege` follows `GRANT ROLE` edges to get each role's inherited privileges and reports the rules listed in [fake-limits.md](../fake-limits.md).
- The masking policy is one `CASE` on `IS_ROLE_IN_SESSION('LEDGER_ANALYST')` with a fixed mask text. The row access policy asks a mapping table (`SECURITY.role_source_map`) whether a session role is mapped to the row's `source_type`.
- `install_macros` reads `policies.sql`, turns each policy into a DuckDB macro with the same body, and defines `IS_ROLE_IN_SESSION` over a table of session roles that `with_session_roles` sets. The table is created by a migration because the migration runner builds every table the tests use.
- The ALTER statements that attach the policies are checked as text, not run.

## Complexity

R roles, G grants. Parsing is one pass over the statements, O(G). Inheritance by search from each role is O(R (R + G)) in the worst case. These are expected from the code, not measured, and the inputs are tens of grants.

## Consequences

- A passing test shows that the policy logic and the grant rules are consistent with our reading of the documentation. It does not show that Snowflake accepts the statements or enforces the policies. The proof script is the only check against an account, and it was never run.
- The macro does not follow the role hierarchy, so a test cannot show what a role that inherits `LEDGER_ANALYST` (such as `SYSADMIN`) sees.
- The least privilege rules name the roles `LEDGER_LOADER`, `LEDGER_ANALYST` and `LEDGER_VIEWER` as defaults. Other role names need the keyword arguments.
- The row access policy maps the loader to every source type. A narrower map would hide rows from the MERGE. The loader sees the mask in `created_by` when it reads, and the MERGE does not need the clear value.
- `SYSADMIN` is not in `role_source_map`, so it sees no rows unless it has a mapped role in the session. `LEDGER_VIEWER` is not mapped to `MANUAL` or `OPENING` on purpose.
- `install_macros` runs the body text of the policy file as DuckDB SQL. The file must be trusted. It is not a sandbox.
- A grant on a whole database counts as a grant on every schema, and a write privilege includes `MODIFY`, `OPERATE`, `MANAGE GRANTS` and any `CREATE` or `APPLY` privilege. `WITH GRANT OPTION` is a finding for every role except the owner.
- Names in the grant files must be unquoted. Quoted names are refused.
