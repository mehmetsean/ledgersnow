# ADR 2: Numbered migrations with checksums

Status: accepted.

Context: the SQL objects need an order, and a file that was applied must not change silently.

Options: one schema file that is replaced on every run (no history, and a change cannot be told from a new file); numbered files `V001__name.sql` and up, applied once each, with the SHA-256 of the file bytes stored in a meta table.

Decision: numbered files. `load_migrations` refuses a gap, a duplicate version, a bad file name, a link, a file over 1,000,000 bytes and a file that is not UTF-8, all with `MigrationError`. `apply` refuses a changed checksum before it runs anything, and runs each new migration in one transaction.

Naming: the `V001__name.sql` pattern (a `V`, a version, two underscores, a description) follows the versioned file names shown in the schemachange README (https://github.com/Snowflake-Labs/schemachange, read 2026-11-25, example `V1.0.0__initial_setup.sql`). This runner is its own code and does not use schemachange tables.

Consequence: to change an applied object, add a new numbered file. The runner works on DuckDB only. The proof script runs the migration files as text on an account, without this runner and without the checksum table. It was never run.
