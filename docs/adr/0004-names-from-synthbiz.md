# ADR 4: Table and column names come from synthbiz

Status: accepted.

Context: the landing tables must match the files that synthbiz writes.

Options: copy the column lists into this repo (they can drift without a signal); read them from `synthbiz.schema` at a pinned commit and compare them with the migrations in a test.

Decision: read them from synthbiz at tag v0.3.0, pinned by commit in pyproject.toml and recorded in DATA.md. Money stays in integer cents in every table, as in the synthbiz files.

Consequence: moving to a new synthbiz tag needs a new pin and may need a new migration. A test compares the pin in pyproject.toml, the pin in DATA.md and the installed package.
