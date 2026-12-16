# Recorded replay protocol

Run: `run-20261216T063046Z-4w34nb6s`.

This directory contains the replay code snapshots, input lock, build manifest and correctness verification associated with the recorded measurements. The runnable Linux kit is in the benchmark's `linux/` directory. This README describes the recorded protocol; its distribution revision is listed separately in `run-manifest.json`.

## Source revisions

- Research code: `0dcfe6556e6e26b5e7a175f4f8d7d54af8c72519`.
- Redis 8.10.1: `3399357e7c17b668289386b8a15a3037bc4527b1`.
- RedisTimeSeries v8.10.0: `66f6f219913c1fdc6a6669ca839ea06313fb9ba1`.

## Cases

The three layouts are packed, rotated and slotted, with matched batched allocation and a 256 KiB chunk budget. Six paired trials use seeds 91, 271, 991, 2311, 5783 and 7481. The two traces each contain 65,536 observations per series.

| Case | Prefill per series | Timed writes across two series | Range calls | Measurement rows |
|---|---:|---:|---:|---:|
| Ocean II writes | 32,758 | 65,556 | 0 | 18 |
| Citi Bike writes | 32,768 | 65,536 | 0 | 18 |
| Citi Bike mixed | 32,768 | 65,536 | 6,554 | 18 |

Receipt-time ties are ordered by event time. The mixed schedule issues a 120,000 ms range query at zero-based write indices divisible by ten, including the first write. Query starts fall in the prefill interval. Seeds vary query windows and execution order; the recorded write traces are repeated unchanged. Replay preserves arrival order without reproducing inter-arrival delays.

The harness starts a fresh Redis process per layout and trial. Citi Bike's two cases share that process, with deletion and prefill between cases. Prefill and correctness checks are outside timing. Communication uses a private local Unix socket, with RDB saves and AOF disabled. Final contents and command counts are verified before each result row is written.

## Inputs and summaries

`inputs.lock.json` records the original source URLs, file sizes, SHA-256 values and projection arguments. The result directory's `inputs/` contains the projected traces. Ocean II uses recorded repository ingestion times; Citi Bike uses trip completion as an arrival proxy, trip start as event time and duration as value, with local timestamps interpreted in `America/New_York`.

The summaries use medians of within-trial throughput ratios. Mixed command throughput includes both writes and range reads; writes/s is reported separately. Server cost includes add and range execution time per write. Memory values are final per-series TS.INFO estimates. All 54 measurement rows are retained.

`kit_sha256` in the run manifest records the kit used during measurement. `documentation_updates` records the revised README's original and distribution hashes. Executable snapshots, input data, timing CSVs, verification records and environment measurements are unchanged. `SHA256SUMS` covers the distributed files, including the updated manifest.
