# ADR 3: SQL text checks with sqlglot and regex rules

Status: accepted.

Context: most Snowflake statement kinds in this project cannot run locally, so a text check is the only local evidence for them.

Options: parse every statement with sqlglot only; write regex rules only; parse with sqlglot and add a regex rule for each statement kind that sqlglot returns as a generic command or fails on.

Decision: the third option. Every statement kind used here was tried with sqlglot 30.35.0. The result is in [fake-limits.md](../fake-limits.md) and is pinned by a test, so a sqlglot upgrade that changes it shows up in the tests. A generic command with no rule is a finding.

Consequence: a rule checks only the clauses it names. Passing the text check does not mean Snowflake accepts the statement.
