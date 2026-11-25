# 0010 A proof script that the owner runs by hand

## Problem

Every other part of this repo runs on DuckDB or is read as text. Nothing shows what Snowflake does with the statements. A reader who wants to know needs a way to run them against an account, and the run must be safe: it must not touch objects that exist already, must stop on missing privileges without hiding the other results, must clean up after itself, and must not write private values to disk.

## Constraints

- The tests and CI use no account and no credentials. A test must not import `snowflake.connector`, and none may open a network connection.
- A run costs credits. It must use a small warehouse that suspends quickly, and a resource monitor.
- Some features may need a higher edition than the account has. A failure must be a result, not a stop.
- The evidence is meant to be shared, so account, user and region must not be in it.
- The plan must be readable without running it.

## Options

1. No script. Describe the steps in a document and let the reader type them. Nothing checks the text of the steps, and the cleanup depends on the reader.
2. A CI job with an account behind secrets. It needs credentials in CI and spends credits on every run, so it conflicts with the constraints above.
3. A deployment tool for Snowflake objects. It applies files, but the steps here also need `PUT`, task runs, waits, role switches and queries whose results are the evidence.
4. A script that builds the whole plan as data (steps with statements and a role), prints it with `--dry-run`, and runs it through a small `Runner` interface. Tests give it a fake runner. This is the chosen option.

## Chosen design

Option 4.

- `names.py` makes one random token and derives every name from it (`LEDGERSNOW_PROOF_<8 hex>` plus a suffix). `rename` replaces the development names in the shipped SQL files in one regex pass with a lookup, so a replaced name is never scanned again.
- `plan.py` builds the list of steps. Most statements are read from the files in `sql/`, so the SQL under test and the SQL on the account are the same text. The rest (monitor, run role, counts, `PUT`, waits, teardown) is built in the same module. A step has a name, a role and a tuple of statements, and one step can run only if another failed (the `AUTO` dynamic table).
- `evidence.py` holds the result types, a scrubber, and the writer. The scrubber replaces the account, user, region, secrets, key path, home folder and local data folders with placeholders in every string and every key, and refuses to write if a value is still found afterwards. The writer makes a temporary folder, writes three files with `O_EXCL` and `O_NOFOLLOW`, and moves the folder into place. It refuses an existing folder and a linked evidence folder (a linked parent folder is allowed), checks both before anything is created on the account, and leaves nothing behind when a write or the move fails.
- `run.py` reads the configuration from environment variables, prints the plan or runs it, and owns the teardown. `connect_real` imports the connector inside the function with `importlib.import_module`. Tests pass a fake `connect`.
- Safety order: preflight (role and name checks) creates nothing. After that, the steps run in a `try` and the teardown in its `finally`, so an error, Ctrl-C, SIGTERM or SIGHUP still drops what was created. One reconnect is tried if the teardown has an error or finds an object left. Evidence is written in an outer `finally`, so the steps that finished are kept.
- The role is `ACCOUNTADMIN` only for the preflight, the monitor, the run role, the warehouse, the usage read and the teardown. Every other step uses a role made for the run, granted to `SYSADMIN`, with the account privileges listed in [proof.md](../proof.md). The script never grants `ACCOUNTADMIN`.

## Complexity

S statements run one at a time, so the work is O(S) round trips. Building the plan reads each SQL file once and renames it in one pass, O(characters). The scrubber is O(V x L) for V private values and L characters of evidence. The wait statements add 60 seconds after `EXECUTE TASK` and 20 seconds in the Time Travel part.

## Consequences

- The tests show that the plan has the intended steps, names and order, that every created name is dropped, that a failed step does not stop the run, that teardown also runs after an interrupt, and that private values are scrubbed. They do not show that the statements work on Snowflake. Only a run does, and none has happened.
- A fake runner models nothing about Snowflake. It records the statements it receives and returns rows the test chooses.
- The grants of the run role are our reading of the privilege list in the documentation (page and date in [proof.md](../proof.md)). A missing one shows up as an error in its step.
- The scrub is a text match. A value that the server changes is not matched unless the change is a different case.
- The script drops by name and prefix. The names are random, and the preflight shows that none exists, so a drop touches only objects of this run.
- The Time Travel read depends on the clock: the waits are sized so that an ordinary query latency cannot move the read outside its window. This is not measured.
