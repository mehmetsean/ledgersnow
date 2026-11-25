# Benchmark: full rebuild against incremental merge

This benchmark runs on the DuckDB fake, not on Snowflake. It compares two ways to bring `CORE.journal_lines` and the trial balance up to date after one new monthly batch arrives, and it checks that both give the same tables. It does not show Snowflake credits, micro-partition behavior, warehouse start time, or the cost of the stream and task machinery. The stream here is a Python offset. The numbers are one machine, one day, and small data (at most about 31 thousand rows).

Baseline: delete all rows of `CORE.journal_lines`, reset the stream, merge every row of `RAW` and rebuild the trial balance snapshot. Candidate: merge only the new batch and refresh the snapshot for its period. Before any number is printed the script compares an md5 of the sorted rows of `CORE.journal_lines` and of the snapshot for every run, and it stops with an error if they differ. Input: synthbiz seed 42, `--anomaly-rate` default. Each run starts from a fresh copy of a prepared database file, so every run sees the same state.

Machine: Darwin 27.2.0 arm64, Python 3.12.13, DuckDB 2.0.1, 10 logical CPUs. Median of 5 runs.

Commands, from the repo folder after `make setup`:

```
.venv/bin/python benchmarks/run.py
.venv/bin/python benchmarks/run.py --quick
```

The second command checks equality only and prints no timings. It runs inside the test suite too.

| size | months | rows in RAW | new batch rows | incremental ms, median (min to max) | full ms, median (min to max) | time ratio of medians | rows read ratio | rows written ratio |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| small | 12 | 1440 | 126 | 21.8 (18.2 to 26.9) | 25.5 (22.7 to 31.0) | 1.2 | 11.4 | 11.5 |
| small | 36 | 4412 | 118 | 24.6 (21.5 to 26.0) | 33.7 (31.7 to 36.2) | 1.4 | 37.4 | 37.2 |
| medium | 12 | 3618 | 338 | 33.0 (24.0 to 54.8) | 33.9 (29.1 to 150.5) | 1.0 | 10.7 | 10.7 |
| medium | 36 | 11158 | 308 | 24.3 (19.8 to 38.8) | 54.0 (45.3 to 61.5) | 2.2 | 36.2 | 36.2 |
| large | 12 | 9932 | 886 | 27.9 (23.7 to 33.6) | 48.5 (45.0 to 67.0) | 1.7 | 11.2 | 11.2 |
| large | 36 | 30748 | 852 | 29.6 (29.4 to 36.7) | 97.2 (85.2 to 113.5) | 3.3 | 36.1 | 36.1 |

Reading the table:

- The row ratios are the deterministic result and the headline: for medium with 12 months the full rebuild had 10.7 times as many input rows as the incremental merge. The 10.7 is an input size ratio by construction (rows in `RAW` over rows in the new batch, 3618 over 338), so it says how much less input the merge reads, not how much faster it is. The time ratio at that set was about 1.0 (33.0 ms against 33.9 ms). Rows are derived from table sizes (rows in the new batch against rows in `RAW`, and merged rows plus trial balance rows of the changed periods), not read from an engine counter. `scripts/reproduce_readme.py --check` recomputes these columns and fails if this table or the README differs. It runs in `make check`.
- Timings are not deterministic. The medians above are a record of one session on a machine that was also doing other work, and nothing reruns them. Two runs of the same command gave medians that differed by more than the ratio shown for the small sets, and a rerun can show the full rebuild as faster than the incremental path at 12 months. Do not quote a time ratio, and do not read a trend into the order of the sets.
- At 12 months the two paths take about the same time, probably because a fixed cost (a transaction, a stream table, a view) takes most of the 20 to 30 ms. This was not profiled.
- The incremental time grows a little with the data, which fits a MERGE that still reads part of `CORE`. This was not profiled either.
- The equality check compares the incremental result with the full rebuild, and both use the same merge code. It shows the two paths agree, not that the merge is right. The independent evidence of correctness is the property test and the differential test against the pure Python `naive_trial_balance` in `tests/test_warehouse_props.py`, and the hand-derived cases in `tests/test_warehouse.py`.
- For the large sets, give the script a work folder on an external disk, for example `--workdir` with a folder on an external disk, so the prepared database files stay off the internal disk.
