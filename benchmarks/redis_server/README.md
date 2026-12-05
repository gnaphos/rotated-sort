# Redis Time Series benchmark

The runner launches its own Redis with a private Unix socket and persistence disabled. It compares the stock uncompressed chunk, the same packed chunk with binary timestamp search, and the experimental rotated chunk. Each test grows 12 series from 2,048 to 3,891 samples per series. Each series stays in one 64 KiB chunk. The rotated layout pays for its offsets from the same chunk payload budget.

The replay includes late timestamps drawn uniformly from earlier in the series. Read workloads use `TS.RANGE` with windows spanning about 32 or 128 nominal sample intervals. The driver uses batches of up to 128 commands, excludes prefill and verification from its timing, and runs three trials in alternating backend order. It reports mean server time per command from `INFO commandstats`, p99 from `INFO latencystats`, end-to-end command throughput, and the series memory reported by `TS.INFO`. The memory figure uses each implementation's chunk accounting, so it does not measure actual process memory or allocator overhead consistently. The `--verify` mode runs the checks for chunk splits, duplicate replacement, deletion, and ordered range replies.

## Build and run

Use a scratch directory with Redis 8.10.1 in `redis-core` and RedisTimeSeries v8.10.0 in `redis-timeseries-8`, including the module's submodules. Build Redis to `redis-core/src/redis-server`. Build the stock Time Series module using its platform dependencies and copy `redistimeseries.so` to `timeseries-stock.so` in the scratch directory. [Redis module version pins](https://github.com/redis/redis/blob/8.10.1/modules/modules.yaml) · [RedisTimeSeries v8.10.0](https://github.com/RedisTimeSeries/RedisTimeSeries/tree/v8.10.0)

From this benchmark directory, with `BENCH_BUILD` set to the absolute scratch directory, prepare the experimental build as follows.

```sh
python3 apply_redis_changes.py "$BENCH_BUILD/redis-timeseries-8"
cp rotated_bench_chunk.c "$BENCH_BUILD/redis-timeseries-8/src/"
c++ -std=c++20 -O3 -DNDEBUG -fPIC -I../.. -c rotated_bench_data.cpp \
    -o "$BENCH_BUILD/redis-timeseries-8/rotated_bench_data.o"
```

Rebuild the module with the same platform dependencies and copy its output to `timeseries-experimental.so` in the scratch directory. Run the driver from this directory.

```sh
python3 compare_redis_server.py "$BENCH_BUILD" --verify
python3 compare_redis_server.py "$BENCH_BUILD" --trials-csv trials.csv > medians.csv
```

The [recorded medians](results/redis-timeseries-arm64.csv) and [per-trial results](results/redis-timeseries-arm64-trials.csv) are from Apple Silicon running macOS 26.7.3. The separate [C++ chunk benchmark](../compare_redis_chunk.cpp) isolates the layouts without Redis command overhead. Its [recorded medians](results/chunk-level-arm64.csv) cover 4, 64, and 256 KiB chunks. All workloads use synthetic arrivals. Persistence, replication, compaction rules, and compressed chunks are outside the benchmark.

## Late-arrival crossover

The [crossover chart](results/late-arrival-crossover.png) gives the percentage gain for the rotated layout over the binary-search packed array. Every point uses paired runs on the same trace. The dot is the median gain and the ribbon spans the first to third quartile. The C++ measure includes all scheduled reads and reports rates from time per insert. The Redis measure includes command execution, socket traffic, and reply decoding. Each harness generates its own synthetic trace at the requested rate by randomly choosing which writes arrive late and drawing their timestamps uniformly from before the current tail.

Run these commands from this directory to regenerate the data and render the chart on macOS.

```sh
python3 compare_redis_server.py "$BENCH_BUILD" --sweep --trials 6 \
    --trials-csv results/redis-late-sweep-arm64-trials.csv > results/redis-late-sweep-arm64.csv
c++ -std=c++20 -O3 -DNDEBUG ../compare_redis_chunk.cpp -o /tmp/compare-redis-chunk
/tmp/compare-redis-chunk --sweep > results/chunk-late-sweep-arm64-trials.csv
python3 summarize_late_arrival_sweep.py | swift render_late_arrival_sweep.swift results
```

[Redis trials](results/redis-late-sweep-arm64-trials.csv) · [C++ trials](results/chunk-late-sweep-arm64-trials.csv) · [Vector PDF](results/late-arrival-crossover.pdf)

## Redis's `redis-benchmark` client

Build `redis-benchmark` from the same Redis checkout as `redis-server`. Run the comparison with the bundled benchmark client and save each trial.

```sh
python3 compare_redis_benchmark.py "$BENCH_BUILD" > results/redis-benchmark-arm64-trials.csv
```

The runner tests the built-in `SET`, `GET`, and `ZADD` workloads with 50 clients, 100,000 operations each, and a random keyspace of 100,000. It also runs 100,000 `TS.ADD` commands with uniform random timestamps against a single series with 50 clients. This is a backfill stress test across many chunks. The full `TS.RANGE` test follows the command shape of the upstream 90,000-sample specification, using 16 clients, two client threads, and no pipelining. The local run uses 320 queries per trial and a deterministic synthetic series. Each measurement uses a local Unix socket without persistence. [Redis benchmark documentation](https://redis.io/docs/latest/management/optimization/benchmarks/) · [Upstream range specification](https://github.com/RedisTimeSeries/RedisTimeSeries/blob/66f6f219913c1fdc6a6669ca839ea06313fb9ba1/tests/benchmarks/scaling-ts_range_90k_datapoints.yml)

The matched comparison uses a 64 KiB uncompressed chunk budget. The stock default compressed 4 KiB configuration provides a separate reference that changes both encoding and chunk size. [Per-trial timings](results/redis-benchmark-arm64-trials.csv)

## Batched growth during backfill

After a chunk fills, the rotated implementation reserves space for up to 64 samples at once. Each inserted sample still advances the logical chunk size by one. Redis uses that logical size for its split threshold and `TS.INFO` includes the reserved space in its series memory estimate.

Keep the original experimental module at `timeseries-experimental.so` and build the updated module to `timeseries-growth.so`. To reproduce the original module, reverse the [growth patch](redis-batched-growth.patch) on a temporary copy of the current bridge source and compile it using the same C++ settings.

```sh
patch -R -o "$BENCH_BUILD/rotated-before-growth.cpp" rotated_bench_data.cpp < redis-batched-growth.patch
python3 compare_redis_benchmark.py "$BENCH_BUILD" --growth-module "$BENCH_BUILD/timeseries-growth.so" \
    --trials 8 > results/redis-growth-arm64-trials.csv
```

This comparison runs just the 64 KiB random-timestamp `TS.ADD` stress test. The runner checks splits, duplicate replacement, deletion, and reverse reads, then checks that all four layouts return the exact same timestamps and values after backfill. The CSV includes Redis's mean server time per add, chunk count, and `TS.INFO` memory estimates. Those estimates do not measure process RSS. [Per-trial timings](results/redis-growth-arm64-trials.csv)

## Crossover with batched growth

The [multi-chunk chart](results/late-arrival-crossover-batched.png) compares the original and updated rotated layouts with the binary-search packed array. Four series each start with 12,288 samples and receive 4,096 timed writes. The replay draws late timestamps uniformly from before the current tail. Range starts are sampled within the prefill time span. Short and wider windows span 32 and 128 nominal sample intervals, respectively. Six paired trials use three synthetic traces and rotate the backend order.

The left panels derive a rate from Redis execution time for all scheduled commands per write. The right panels show end-to-end command throughput, including socket traffic and reply decoding. Each dot represents the median paired gain and the shading spans the middle half of the paired gains. Every run checks command counts, the sample count of each series, and the exact sorted samples of one series.

```sh
python3 compare_growth_sweep.py "$BENCH_BUILD" --growth-module "$BENCH_BUILD/timeseries-growth.so" \
    > results/redis-growth-sweep-arm64-trials.csv
python3 summarize_late_arrival_sweep.py --growth | swift render_late_arrival_sweep.swift results --growth
```

[Per-trial timings](results/redis-growth-sweep-arm64-trials.csv) · [Vector PDF](results/late-arrival-crossover-batched.pdf)

## Slotted chunk comparison

The native chunk benchmark compares packing, rotation, and a PostgreSQL-inspired layout with 16-bit slot identifiers. It uses payload and metadata budgets of 4, 64, and 256 KiB and gives all three layouts the same samples and scheduled reads. The replay ends at 95% of the slotted layout's capacity to fit all three layouts. This test runs in C++ and measures individual chunks.

```sh
c++ -std=c++20 -O3 -DNDEBUG ../compare_redis_chunk.cpp -o /tmp/compare-redis-chunk
/tmp/compare-redis-chunk --verify
/tmp/compare-redis-chunk --slotted > results/chunk-slotted-arm64-trials.csv
```

[Per-trial timings](results/chunk-slotted-arm64-trials.csv)
