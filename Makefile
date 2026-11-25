PY := $(shell cat .python-version)
VENV ?= .venv
DASHRE := \xe2(\x80[\x90-\x95\xaa-\xae]|\x88\x92|\x81[\xa6-\xa9])

.PHONY: setup lint types dashes sql readme test check

setup:
	uv venv --clear --python $(PY) $(VENV)
	uv pip install --python $(VENV)/bin/python -e ".[dev]"

lint:
	$(VENV)/bin/ruff check . && $(VENV)/bin/ruff format --check .

types:
	$(VENV)/bin/mypy --strict src tests benchmarks

dashes:
	@! LC_ALL=C git grep -nIP --untracked '$(DASHRE)' -- .
	@git ls-files -z --cached --others --exclude-standard | perl -0ne 'exit 1 if /$(DASHRE)/'
	@echo dash check ok

sql:
	$(VENV)/bin/python -m ledgersnow.sqlcheck sql

readme:
	$(VENV)/bin/python scripts/reproduce_readme.py --check

test:
	$(VENV)/bin/pytest

check: lint types dashes sql readme test
