# Data

All data in this repo is synthetic. No data files are stored in the repo: tests generate them with synthbiz.

Used: synthbiz (https://github.com/mehmetsean/synthbiz, tag v0.3.0, commit 5ce1ee1e0b555e52c168f271303bb99308a3eaa7). The synthbiz LICENSE file at that commit reads: Copyright (c) 2026 Mehmet Tuzunkan. All rights reserved. Check: `gh api "repos/mehmetsean/synthbiz/contents/LICENSE?ref=5ce1ee1e0b555e52c168f271303bb99308a3eaa7" --jq .content | base64 -d | head -1`

Check the tag: `gh api repos/mehmetsean/synthbiz/git/refs/tags/v0.3.0 -q '.object.type + " " + .object.sha'` prints `commit 5ce1ee1e0b555e52c168f271303bb99308a3eaa7`, so the tag points at the commit directly.

Check the pin: `tests/test_docs.py` compares the commit in this file with pyproject.toml and with the installed synthbiz. By hand: `grep synthbiz pyproject.toml` shows the same commit hash.

Table and column names come from `synthbiz.schema` at the pinned commit (`src/ledgersnow/schema.py`). `tests/test_schema.py` compares them with the header row of the CSV files that synthbiz writes, and `tests/test_sql_files.py` compares them with the columns of the landing and core tables created by the migrations. The Parquet column names are compared the same way, and `fake_copy.py` refuses a CSV or Parquet file whose columns differ from them.

No real ledger, bank or company data is used or stored. The demo reports and the proof evidence carry the same all rights reserved notice as the code. The demo and the proof script generate the same synthbiz data (seed 42, three months) in a temporary folder at run time and keep none of it in the repo. The proof evidence folder is ignored by git.

Money columns are integer cents. Check, in a synthbiz checkout: `git show 5ce1ee1e0b555e52c168f271303bb99308a3eaa7:src/synthbiz/schema.py | grep -n _cents`. The landing and core tables use `NUMBER(18,0)` for them, and `tests/test_sql_files.py` compares each column type with the synthbiz type.
