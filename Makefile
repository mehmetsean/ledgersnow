PY := $(shell cat .python-version)
VENV ?= .venv

.PHONY: setup lint types dashes sql test check

setup:
	uv venv --clear --python $(PY) $(VENV)
	uv pip install --python $(VENV)/bin/python -e ".[dev]"

lint:
	$(VENV)/bin/ruff check . && $(VENV)/bin/ruff format --check .

types:
	$(VENV)/bin/mypy --strict src tests

dashes:
	@! LC_ALL=C git grep -nIP --untracked '\xe2\x80[\x93\x94]' -- . && echo dash check ok

sql:
	$(VENV)/bin/python -m ledgersnow.sqlcheck sql

test:
	$(VENV)/bin/pytest

check: lint types dashes sql test
