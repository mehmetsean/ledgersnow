# 0006 Change capture with a stream, a MERGE and a model

## Problem

New journal lines arrive as files. A corrected line arrives as a second row with the same `line_id`. `CORE` must hold one row per `line_id`, and the work per batch should depend on the batch, not on the whole ledger.

## Constraints

- COPY only inserts into `RAW`, so a correction is never a delete and insert pair there.
- A MERGE with several source rows for one target row is an error by default on Snowflake, so the source must be deduplicated first.
- Nothing runs on Snowflake here. The stream, the task graph and the dynamic table can only be checked as text, and a model stands in for the stream.

## Options

1. Rebuild `CORE` from all of `RAW` after each load. Simple, and the work grows with the ledger.
2. A stream on `RAW.journal_lines`, a root task with `WHEN SYSTEM$STREAM_HAS_DATA`, a child task with a MERGE. The work follows the batch. More objects to get right, and none of them run here.
3. A dynamic table for `CORE`. The dedup rule needs a window function, and the incremental refresh claim cannot be checked here.

## Chosen design

Option 2. The stream is append-only. The MERGE source keeps the newest row per `line_id` (newest `_loaded_at`, then largest `_file_name`, then largest `_file_row_number`). A matched `CORE` row is updated only when the source `_loaded_at` is the same or newer, so a late load with an older clock does not overwrite a newer row. The MERGE SQL lives once, in the child task of `V008__task_graph.sql`. `warehouse.merge_core` reads that task body and runs it on DuckDB against a table that holds the pending stream rows with the columns `METADATA$ACTION` and `METADATA$ISUPDATE`. The offset moves in the same transaction, as it does on Snowflake at commit.

The trial balance is one dynamic table (`TARGET_LAG` 1 minute, `REFRESH_MODE = INCREMENTAL`). Its query ran as a view on DuckDB. A snapshot table is kept in step for the changed periods only, so the benchmark has an incremental path. The snapshot is the fake of the refresh and not a Snowflake object.

## Complexity

N rows in the batch, T rows in `CORE`, P rows of the trial balance for the changed periods. These bounds are expected from the engine design, not measured. Stream read: O(N). Dedup: O(N log N) for the window sort. MERGE: O(N) to build the hash table on the source. How much of `CORE` DuckDB reads was not profiled. Trial balance refresh: O(rows of the changed periods). Full rebuild: O(T log T).

## Consequences

- The benchmark ([benchmark.md](../benchmark.md)) measures the DuckDB fake. It says nothing about Snowflake credits or latency.
- A correction can move a line to another period, so `merge_core` records the old and the new period of every merged line as changed.
- Putting back older content under a file name is skipped by the COPY model, so it never reaches the stream.
- The dynamic table may not support incremental refresh on Snowflake. This stays unproven until the proof script runs against an account. The script retries with `AUTO` and records both results.
