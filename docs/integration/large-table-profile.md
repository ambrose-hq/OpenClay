# Large table measurements

One pass of local API measurements against PostgreSQL 16. Baseline
`f66b84b` includes the company memory changes before profiling. The last
column counts SQLAlchemy cursor executions, including transaction control.
One bulk execution can write many rows. The PR and the OpenCrawl thread
also report repeat measurements on separate databases.

| Rows | API operation | Before (s) | After (s) | SQL calls before → after |
| ---: | --- | ---: | ---: | ---: |
| 10,000 | First 100 rows | 0.013 | 0.013 | 12 → 12 |
| 10,000 | Full grid | 0.177 | 0.130 | 11 → 11 |
| 10,000 | Cached run | 0.865 | 0.526 | 334 → 40 |
| 10,000 | Simulate | 0.837 | 0.660 | 19 → 17 |
| 50,000 | First 100 rows | 0.010 | 0.010 | 12 → 12 |
| 50,000 | Full grid | 0.851 | 0.607 | 11 → 11 |
| 50,000 | Cached run | 3.623 | 2.865 | 1,614 → 120 |
| 50,000 | Simulate | 4.158 | 3.468 | 19 → 17 |

## Workload

Run `python -m pytest -s -q tests/profile_tables.py` against a disposable,
migrated PostgreSQL database. The test seeds synthetic company rows with a
numeric input and a Boolean formula in test mode. It runs ANALYZE on the
seeded tables before measuring. It calls the FastAPI app through TestClient,
including serialization, with no external services or browser rendering.

- The versioned grid returns the first 100 rows. The unpaginated grid
  returns every row and both results.
- A zero-budget run reuses both local cells for every row. This measures
  planning and snapshot creation, without provider latency or worker queues.
- Simulate changes the employee threshold from 200 to 500 and saves a draft
  for the entire table. The test verifies that the match rate falls from
  80% to 50%. The 50,000-row preview still returns about 9.8 MB.

## Changes

1. Simulate reads just the live fields needed for evaluation. It builds the
   response before commit and returns it after commit, avoiding a second
   read of the saved preview.
2. Cached runs read up to 2,000 rows after a batch with no queued work,
   keep the worker batch at 250, reuse recipe definitions and skip failed
   dependency lookups when no failures exist.
3. The grid reads live pointers by the table's selected column IDs. It avoids
   constructing full ORM objects and skips large note lookups in workspaces
   with no notes.

In a separate test without ANALYZE, the original 50,000-row grid query
was cancelled after more than three minutes. The revised full grid returned
in 0.640 s on a fresh database with `PROFILE_SKIP_ANALYZE=1`. This is a
single observation, excluded from the table. Planner statistics, local
load and cache state can affect timings. These figures do not predict
production latency or throughput under concurrent users.
