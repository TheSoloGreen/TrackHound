# Dashboard benchmark

Run `python benchmark_dashboard.py` in the backend environment. It seeds a
temporary SQLite database, warms the connection, measures five complete
dashboard calls per size, counts statements, and prints the query plan.
The data includes three media types, overlapping default and language issues,
and 300 titles. The benchmark checks that the overlaps survive aggregation.

| Files | v0.6.0 median (25 queries) | Grouped median (2 queries) |
| ---: | ---: | ---: |
| 30,000 | 217.9 ms | 52.6 ms |
| 100,000 | 692.7 ms | 168.4 ms |

Measured on the development Windows host with Python 3.13, SQLite and the same
locked environment for both runs. These timings exclude network, browser,
installation-specific disk activity and data distribution. They are reference
measurements, not fixed CI timing thresholds.

SQLite uses the media file owner index, the show primary key for the optional
owner-scoped title join, and the covering (media_file_id, code) primary key
for structured issue membership. Grouping uses a temporary B-tree. The earlier
plan repeated the owner and issue lookups across separate totals and cells.
Adding another index on these columns would duplicate existing work. Legacy
text checks are limited to unconverted rows. The query-count regression and
dashboard/filter/export parity tests run in CI.
