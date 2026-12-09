# Duet notes

Short notes on decisions made during unattended review work, one line each.

- 2026-12-09: no Dependabot file was added, because `tests/test_docs.py` checks that there is none and the CHANGELOG says so on purpose.
- 2026-12-09: CONTRIBUTING.md repeats the README rule (no outside code contributions, bug reports by issue are fine) instead of inviting pull requests.
- 2026-12-09: the proof script was run only with `--dry-run`. Running it for real needs a Snowflake account and credentials, so it was skipped.
- 2026-12-09: no README badges were added, because none of the other ledger repos use them.
