# Linux replay benchmark

This kit runs three Linux/x86-64 replay cases for *Mutable Chunk Layouts for Time-Series Backfill: An Experimental Study*. It contains the raw inputs and support scripts for the pinned benchmark. Running it produces 54 timing rows: six paired trials of packed, rotated and slotted storage in each case.

## Requirements and use

Use Linux/x86-64, Python 3.9 or later, the system `America/New_York` timezone data, and a build produced by the accompanying [build script](build-linux-timing.sh). The Python replay scripts use only the standard library. Building Redis and RedisTimeSeries requires their build dependencies, including GCC/G++, Make, CMake, Git, the autotools, OpenSSL development files, and Python with pip. These dependencies must be installed before building.

The build directory must contain the three pinned source checkouts, Redis, the stock and three matched modules, `build-manifest.json`, and a passing four-module `verification.json`. The runner checks their revisions and hashes before starting. The [resume script](resume-linux-timing.sh) applies only to a build stopped at the stock TimeSeries Python/pip check, with Redis already built and the TimeSeries source still unpatched.

From this directory, build into a new directory after installing the prerequisites:

```bash
export MYPY="$(command -v python3)"
"$MYPY" -m pip --version
bash build-linux-timing.sh "$HOME/rls-linux"
```

The explicit Python selection is used by RedisTimeSeries' build tools. Once verification passes, verify the kit and start a replay:

```bash
sha256sum -c SHA256SUMS
python3 -u run_linux_replays.py --build-root "$HOME/rls-linux"
```

Run as a non-root user with Python assertions enabled; do not use `python -O`. Run while the machine is otherwise quiet, with no concurrent compilation or benchmarks. CPU affinity must include at least two CPUs: the client launches Redis, which inherits its affinity. The runner records affinity, topology and exposed resource controls without changing them.

Progress is printed after each layout/trial. Successful completion prints `LINUX REPLAYS COMPLETE`, the three rotation/packed comparisons, and the path of a `run-…-complete.zip` archive. Each invocation creates a new directory under `--build-root/linux-results`. Interrupted or failed runs retain their logs and partial CSVs in an incomplete archive; a new invocation starts a full set of trials. Partial trials from separate sessions are not combined.

## Cases and protocol

| Case | Chunk budget | Read schedule | Layouts | Paired trials | CSV rows |
|---|---:|---|---|---:|---:|
| Ocean II | 256 KiB | Writes only | Packed, rotated, slotted | 6 | 18 |
| Citi Bike | 256 KiB | Writes only | Packed, rotated, slotted | 6 | 18 |
| Citi Bike | 256 KiB | A two-minute range approximately every ten writes | Packed, rotated, slotted | 6 | 18 |

The layouts use the matched adapter and batched allocation policy. The byte budget includes layout metadata, so capacities and later chunk boundaries can differ. Stock compressed and uncompressed modules are covered by the build verification; the timing cases compare the three matched layouts.

| Component | Revision |
|---|---|
| Research source | `0dcfe6556e6e26b5e7a175f4f8d7d54af8c72519` |
| Redis 8.10.1 | `3399357e7c17b668289386b8a15a3037bc4527b1` |
| RedisTimeSeries v8.10.0 | `66f6f219913c1fdc6a6669ca839ea06313fb9ba1` |

Each case contains two identical series with 65,536 observations per series. Ocean II prefills 32,758 observations and times the remaining 32,778. Citi Bike prefills 32,768 and times 32,768. Receipt-time ties use ascending event time, and query width is 120,000 ms in trace time units.

The six trial seeds are 91, 271, 991, 2311, 5783 and 7481, in that order. Layout order rotates across trials. Citi Bike's two cases are shuffled consistently across layouts within a trial. The repeats use the same recorded write trace; seeds vary query windows and execution order. Arrival order is replayed without sleeps for the original arrival gaps.

The upstream harness starts a fresh Redis process for each layout and trial. The two Citi Bike cases share that process, with deletion and prefill between cases. Prefill and verification are outside the timed command replay. There is no separate steady-state warmup phase.

For the mixed case, the pinned driver issues queries after zero-based write indices divisible by ten, including the first write. Counts across both series are:

| Case | Timed writes | Range calls | Total timed commands |
|---|---:|---:|---:|
| Ocean II writes | 65,556 | 0 | 65,556 |
| Citi Bike writes | 65,536 | 0 | 65,536 |
| Citi Bike mixed | 65,536 | 6,554 | 72,090 |

The driver checks Redis's command counts and the complete sorted final contents of both series before emitting each row. It communicates through a private Unix socket, with RDB saves and AOF disabled.

## Inputs

The raw downloads are in `inputs/raw/`. `inputs.lock.json` records their source URLs, lengths and SHA-256 hashes, the projection commands, and the expected projected CSV hashes. Before timing, the runner verifies the raw inputs, runs the pinned projections, and verifies the CSVs. A mismatch stops the run.

**Ocean II** is the 65,536-observation G1135 glider recovery slice. Its Ocean Observatories Initiative OPeNDAP response supplies observation time, repository ingestion time and depth. The 32,758-observation prefill ends at an ingestion-time boundary.

**Citi Bike** uses the June 2026 Jersey City archive. The projection selects the first 65,536 valid trips in completion order, with trip start as event time, completion as an arrival proxy, and duration as value. Completion is not a measured database-ingestion timestamp. Local times use `America/New_York`.

| Input | Raw SHA-256 | Projected CSV SHA-256 |
|---|---|---|
| Ocean II | `40eefe7726c76223d9b319342b680c3d68c08a5d8845a5cbcce1c2d76264c78d` | `3c251367ebd54f9811dbf83a0fc16836d524447f1c720e4a1f5453196ad5a276` |
| Citi Bike | `db9ef503532e30edfef457553a827d7485e2c9442ec131a538ae75f8d464322d` | `42ddbd66b412603a5548f3dbeb9667613ae887c1648dbec085a90fc61acad094` |

These hashes identify the downloads prepared for the Linux run. The earlier upstream experiments did not record raw-download hashes. The projected workloads were independently compared with committed diagnostics for arrival profiles, packed movement/depth counts, and Citi Bike query boundaries. Those checks establish agreement on these workload properties; historical byte identity cannot be checked.

Sources:

- [Benchmark source](https://github.com/gnaphos/rotated-sort/tree/main/benchmarks/redis_server). The measured software revision is recorded in the protocol table above.
- [Ocean Observatories Initiative data access](https://oceanobservatories.org/data-access/); the exact G1135 URL is in `inputs.lock.json`.
- [Citi Bike system data](https://citibikenyc.com/system-data) and the [June 2026 Jersey City archive](https://s3.amazonaws.com/tripdata/JC-202606-citibike-tripdata.csv.zip).

## Results and provenance

Each results archive contains:

- The 18-row Ocean II and 36-row Citi Bike CSVs, plus Markdown and JSON summaries with every paired ratio.
- Projection and replay arguments, source/input/binary hashes, run timestamps, build verification and the build manifest.
- Environment snapshots before and after the run: hardware, affinity, exposed CPU quotas and frequency controls, load and software versions.
- Projected trace CSVs, projection profiles, progress and Redis logs, copies of the support scripts, and file checksums.

Raw downloads remain in the kit; the results archive contains their provenance and projected traces.

The archived run contains the executable snapshots used during measurement. The scripts in this directory differ only in comments, docstrings and diagnostic messages; `SHA256SUMS` identifies this version. The protocol, input data and benchmark logic are unchanged.

## Reading the summaries

The summarizer requires all 54 rows, checks layouts, modes, seeds, input late fractions and pairing, and rejects invalid values or duplicate/missing rows. A complete summary establishes CSV completeness; environment records provide the machine context.

A comparison is the median of six within-trial speed ratios. Quartiles, observed ranges, win/tie/loss counts and individual pairs describe repeat variability. They are not confidence intervals or significance tests. The ratios are calculated before aggregation, so they can differ from ratios of the displayed median rates.

Write-only command throughput equals writes/s. Mixed command throughput includes reads; the separate writes/s column uses the protocol command counts. Server comparisons use cumulative add-plus-range execution time divided by writes, rather than reconstructing total cost from rounded per-call means.

`TS.INFO` values estimate per-series allocation, not process RSS. Host memory snapshots describe the environment and do not measure Redis process memory.

The cases check the contrast between deep historical insertion in Ocean II and shallow insertion in Citi Bike, including one mixed workload. They cover one chunk budget and do not reproduce the paper's full sweep. Comparisons with Apple Silicon change CPU, OS, compiler and allocator together, so they do not isolate an architectural cause. The mixed case also retains each layout's chunk history and iterator allocation behavior; it does not isolate allocation as the cause of a read-performance difference.
