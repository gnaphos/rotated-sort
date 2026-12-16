# Redis Time Series benchmark

The runner launches its own Redis with a private Unix socket and persistence disabled. It compares the stock uncompressed chunk, the same packed chunk with binary timestamp search, and the experimental rotated chunk. Each test grows 12 series from 2,048 to 3,891 samples per series. Each series stays in one 64 KiB chunk. The rotated layout pays for its offsets from the same chunk payload budget.

The replay includes late timestamps drawn uniformly from earlier in the series. Read workloads use `TS.RANGE` with windows spanning about 32 or 128 nominal sample intervals. The driver uses batches of up to 128 commands, excludes prefill and verification from its timing, and runs three trials in alternating backend order. It reports mean server time per command from `INFO commandstats`, p99 from `INFO latencystats`, end-to-end command throughput, and the series memory reported by `TS.INFO`. The memory figure uses each implementation's chunk accounting, so it does not measure actual process memory or allocator overhead consistently. The `--verify` mode runs the checks for chunk splits, duplicate replacement, deletion, and ordered range replies.

## Linux validation

The [Linux replay guide](linux/README.md) provides the Ubuntu build and replay commands, pinned Ocean II and Citi Bike inputs, and the archived six-trial results. The [paper build guide](../../paper/README.md) describes table generation and independent result checks.

## Build and run

Use a scratch directory with Redis 8.10.1 in `redis-core` and RedisTimeSeries v8.10.0 in `redis-timeseries-8`, including the module's submodules. Build Redis to `redis-core/src/redis-server`. Build the stock Time Series module using its platform dependencies and copy `redistimeseries.so` to `timeseries-stock.so` in the scratch directory. [Redis module version pins](https://github.com/redis/redis/blob/8.10.1/modules/modules.yaml) · [RedisTimeSeries v8.10.0](https://github.com/RedisTimeSeries/RedisTimeSeries/tree/v8.10.0)

From this benchmark directory, with `BENCH_BUILD` set to the absolute scratch directory, prepare the experimental build as follows.

```sh
git -C "$BENCH_BUILD/redis-timeseries-8" apply "$PWD/redis-experimental.patch"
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

Keep the original experimental module at `timeseries-experimental.so` and build the updated module to `timeseries-growth.so`. To rebuild the single-sample growth variant with the current bridge, add `-DRLS_BENCH_SINGLE_SAMPLE_GROWTH` when compiling `rotated_bench_data.cpp` and link it into the baseline module. The [original patch](redis-batched-growth.patch) records the change that introduced batching.

```sh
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

[Per-trial timings](results/chunk-slotted-arm64-trials.csv) · [Paper source](../../paper/rotated-backfill.tex)

## Redis replay by lateness distance and burst length

The replay compares stock uncompressed Redis Time Series with three layouts using the same Redis adapter and batched growth policy. The matched layouts are a packed array with binary search, the rotated array, and an array of samples indexed by sorted 16-bit slot identifiers. They use the same configured chunk-byte budget, including layout metadata. Their final series sizes can differ.

Use the pinned build above, preserve the stock module, and apply `redis-replay-metrics.patch` after `redis-experimental.patch`. The replay patch exposes the cumulative number of backing-buffer growths and chunk splits via `INFO timeseries_chunk_replay`. Build and link the bridge with `-DRLS_BENCH_PACKED` for `timeseries-replay-packed.so`, with `-DRLS_BENCH_SLOTTED` for `timeseries-replay-slotted.so`, and with neither flag for `timeseries-replay-rotated.so`. Copy the three modules to a common directory and pass it as `REPLAY_MODULES`.

```sh
python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" --trials 6 \
    > results/redis-backfill-patterns-arm64-trials.csv
```

The default sweep tests 64 and 256 KiB chunks, 10% and 50% late writes, 1–64 or 4,096–8,192 nominal sample intervals of lateness, and scattered or 64-write bursts. It runs each case with writes only and with one short range read per ten writes. Each trial replays the same workload on all four layouts and checks the full contents of both series after timing. The per-trial CSV records command throughput, Redis execution time, layout counters, and the per-series memory estimate from `TS.INFO`. The counters cover both series during timed replay and count each capacity growth or split once. The memory figures are final allocation estimates from the module.

For observed arrivals, pass `--trace /path/to/arrivals.csv` with integer `event_time_ms` and `arrival_time_ms` columns, or use the matching `_us` columns for microsecond timestamps. The runner orders records by arrival time, using file order for ties by default, and assigns distinct Redis timestamps to records that share an event time. By default the CSV needs at least three nominal chunks' worth of records and the first two chunks' worth serve as prefill. Use `--trace-prefill` to set a fixed prefill count and `--range-every 0` to replay writes only.

### NOAA MADIS METAR replay

The projected trace retains the observation time (`timeObs`), receipt time (`timeReceived`), and station identifier from NOAA's 2026-12-04 00:00 UTC nominal-hour file. It contains 8,013 reports from 4,637 stations. Observation times span 23:45–00:44 UTC and recorded receipt times span 23:38–01:40 UTC. The source file was `20261204_0000.gz` with SHA-256 `c579c64f97320a5fe90a6109a18e3946fb23f0c43dd3453fa1d23f2d122ffc32`. Regenerate the projected trace with `python3 project_madis_trace.py /path/to/20261204_0000.gz > results/madis-metar-20261204-00-arrivals.csv`. [NOAA data archive](https://madis-data.ncep.noaa.gov/madisPublic1/data/point/metar/netcdf/) · [NOAA METAR documentation](https://madis.ncep.noaa.gov/madis_metar.shtml)

The replay combines all stations into one logical ingestion stream and runs it on two identical Redis keys. Each observation receives a distinct Redis timestamp within its original event-time bucket and an ordinal-derived value. The first 4,260 arrivals through 00:10 UTC are sorted for prefill, and the remaining 3,753 are written in receipt-minute order. Because the receipt clock is quantized to minutes, we measure both archive order and ascending observation time within ties. The mixed workload adds one 60-second range query per ten writes, with starts sampled from the prefill time span. The four layouts use uncompressed chunks and local Redis without persistence. The archive window contains enough reports for the 4 and 64 KiB budgets.

```sh
python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" \
    --trace results/madis-metar-20261204-00-arrivals.csv --trace-prefill 4260 \
    --receipt-ties file-order event-ascending --trace-range-ms 60000 \
    --chunks 4 64 --range-every 0 10 --trials 12 \
    > results/redis-madis-metar-20261204-00-arm64-trials.csv
```

### Stock Redis compression on the NOAA replay

The compressed comparison includes the stock Redis `COMPRESSED` encoding at its default 4 KiB chunk size and at 64 KiB. All five layouts receive the same observations. The temperature trace keeps the original `temperature` field in Kelvin as the sample value. After excluding 59 reports with missing temperatures, 7,954 observations remain. The first 4,227 arrivals cover the same prefill period through 00:10 UTC as the timestamp-only replay. The optional `value` column sets the values used in Redis and the receipt ordering and timestamp tie-breaking rules are the same as above. Regenerate the temperature trace with `python3 project_madis_trace.py --temperature /path/to/20261204_0000.gz > results/madis-metar-20261204-00-temperature.csv`. [Redis encoding and chunk sizes](https://redis.io/docs/latest/commands/ts.create/) · [NOAA METAR variables](https://madis.ncep.noaa.gov/sfc_metar_variable_list.shtml)

```sh
python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" \
    --trace results/madis-metar-20261204-00-temperature.csv --trace-prefill 4227 \
    --receipt-ties file-order event-ascending --trace-range-ms 60000 \
    --chunks 4 64 --range-every 0 10 --trials 12 --include-compressed \
    > results/redis-madis-compressed-temperature-arm64-trials.csv
```

For the value sensitivity check, remove the `value` column to retain the same observations and generate ordinal values. Run the same command with this trace, six trials, and `--layouts stock-compressed rotated-batched` to test the two layouts. Each replay checks the encoding, chunk target, command counts, and all final timestamps and values of both series. `TS.INFO` reports the per-series memory estimate.

### Tardis trade captures

The arrival profiles cover the public Binance Futures BTCUSDT sample for 2020-02-01, BitMEX XBTUSD for 2019-07-01, and OKX Spot BTC-USDT for 2020-01-01. Across these three days the exchange timestamp never decreases in capture order. The Redis replay uses the first 49,152 Binance records, preserving receipt order, exchange timestamps, and trade prices. It preloads 32,768 records, then times 16,384 writes per series. The mixed workload adds one one-second range read per ten writes. The per-trial CSV combines separate runs at 4 KiB and at 64 and 256 KiB. [Binance Futures source](https://docs.tardis.dev/historical-data-details/binance-futures) · [BitMEX source](https://docs.tardis.dev/historical-data-details/bitmex) · [OKX Spot source](https://docs.tardis.dev/historical-data-details/okex)

```sh
python3 project_tardis_trade_trace.py /path/to/binance-trades.csv.gz --trace /tmp/binance-trace.csv
python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" \
    --trace /tmp/binance-trace.csv --trace-prefill 32768 --trace-range-ms 1000 \
    --chunks 4 64 256 --range-every 0 10 --trials 6 --include-compressed
```

### Ocean glider recovery replay

The source is deployment 0001 of the Ocean Observatories Initiative coastal glider CTD `CE05MOAS-G0871-05-CTDGVM000`, recovered-host stream `ctdgv_m_glider_instrument_recovered`. The replay uses archive rows `0:1:65535` and retains observation time, recorded granule ingestion time, and depth. These observations cover parts of January 21–24, 2021 UTC and were ingested over about 19 seconds on July 3, 2021 UTC. Sort by ingestion time, preserving archive order for ties, which is already observation order within ties for this slice. Preload the earliest 32,768 ingested rows and time the remaining 32,768 writes per series. The mixed run adds one two-minute range read per ten writes. [Source file and field metadata](https://thredds.dataexplorer.oceanobservatories.org/thredds/dodsC/ooigoldcopy/public/CE05MOAS-G0871-04-DOSTAM000-recovered_host-dosta_abcdjm_glider_recovered/deployment0001_CE05MOAS-G0871-05-CTDGVM000-recovered_host-ctdgv_m_glider_instrument_recovered_20210121T180500.597000-20210324T201353.059000.nc.html)

Save the [three-array ASCII subset](https://thredds.dataexplorer.oceanobservatories.org/thredds/dodsC/ooigoldcopy/public/CE05MOAS-G0871-04-DOSTAM000-recovered_host-dosta_abcdjm_glider_recovered/deployment0001_CE05MOAS-G0871-05-CTDGVM000-recovered_host-ctdgv_m_glider_instrument_recovered_20210121T180500.597000-20210324T201353.059000.nc.ascii?ingestion_timestamp%5B0:1:65535%5D,time%5B0:1:65535%5D,depth%5B0:1:65535%5D) as `ooi-subset.txt`. The projection script also reports how many samples each insertion would shift within its target packed chunk, using the pinned Redis split rule and the packed layout's logical capacity.

```sh
python3 project_ooi_trace.py ooi-subset.txt /tmp/ooi-trace.csv
python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" \
    --trace /tmp/ooi-trace.csv --trace-prefill 32768 --trace-range-ms 120000 \
    --chunks 64 256 --range-every 0 10 --trials 6
```

Data were provided by the Ocean Observatories Initiative, a program sponsored by the U.S. National Science Foundation. [OOI citation guidance](https://oceanobservatories.org/how-to-use-acknowledge-and-cite-data/)

### Second ocean recovery and Citi Bike completion-order replay

The second ocean replay uses deployment 0001 of `CE05MOAS-G1135-05-CTDGVM000`, the recovered-host CTD stream from a different glider. It uses the first 65,536 archive observations, covering parts of May 20–22, 2025 UTC, with recorded ingestion times spanning about 37 seconds on January 6, 2026 UTC. The first 32,758 ingested rows serve as prefill, which ends just before the receipt timestamp shared by the rows around the midpoint. The remaining 32,778 writes use measured depth as their value. [G1135 dataset metadata](https://thredds.dataexplorer.oceanobservatories.org/thredds/dodsC/ooigoldcopy/public/CE05MOAS-G1135-04-DOSTAM000-recovered_host-dosta_abcdjm_glider_recovered/deployment0001_CE05MOAS-G1135-05-CTDGVM000-recovered_host-ctdgv_m_glider_instrument_recovered_20250520T195452.121000-20250728T165946.008000.nc.html) · [G1135 ASCII subset](https://thredds.dataexplorer.oceanobservatories.org/thredds/dodsC/ooigoldcopy/public/CE05MOAS-G1135-04-DOSTAM000-recovered_host-dosta_abcdjm_glider_recovered/deployment0001_CE05MOAS-G1135-05-CTDGVM000-recovered_host-ctdgv_m_glider_instrument_recovered_20250520T195452.121000-20250728T165946.008000.nc.ascii?ingestion_timestamp%5B0:1:65535%5D,time%5B0:1:65535%5D,depth%5B0:1:65535%5D)

The Citi Bike replay uses the first 65,536 completed trips from the Jersey City area June 2026 archive, ordered by trip end, with trip start as event time and duration in seconds as the value. Trip completion supplies an arrival proxy. The replay keeps the rides in one logical series and uses the first 32,768 records as prefill. Both datasets break ties in recorded ingestion or trip completion time by ascending event time. Each case has six paired trials at 64 and 256 KiB and includes both writes alone and one two-minute range read per ten writes. [Citi Bike data dictionary](https://citibikenyc.com/system-data) · [June 2026 archive](https://s3.amazonaws.com/tripdata/JC-202606-citibike-tripdata.csv.zip)

```sh
python3 project_ooi_trace.py g1135-subset.txt /tmp/g1135-trace.csv --prefill 32758
python3 project_citibike_trace.py /tmp/citibike-trace.csv JC-202606-citibike-tripdata.csv.zip

python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" \
    --trace /tmp/g1135-trace.csv --trace-prefill 32758 --receipt-ties event-ascending \
    --trace-range-ms 120000 --chunks 64 256 --range-every 0 10 --trials 6
python3 compare_backfill_patterns.py "$BENCH_BUILD" "$REPLAY_MODULES" \
    --trace /tmp/citibike-trace.csv --trace-prefill 32768 --receipt-ties event-ascending \
    --trace-range-ms 120000 --chunks 64 256 --range-every 0 10 --trials 6
```

## Write and range diagnostics

Preserve the original matched modules in `REPLAY_MODULES` for timing. For diagnostics, apply `redis-range-diagnostics.patch` after the replay metrics patch and copy `benchmark_diagnostics.h` and `rotated_bench_chunk.c` into the RedisTimeSeries source directory. Define `RLS_BENCH_DIAGNOSTICS` when compiling `rotated_bench_data.cpp`, `rotated_bench_chunk.c`, and `series_iterator.c`. Rebuild all three layouts with the same layout flags as above, saving the modules in `DIAGNOSTIC_MODULES`. For the allocation control, rebuild `series_iterator.c` with both `RLS_BENCH_DIAGNOSTICS` and `RLS_BENCH_FIXED_QUERY_SCRATCH=24576`, relink the three layouts, and save them in `FIXED_SCRATCH_MODULES`. Recompile the C objects when changing their flags.

Run the diagnostics using the projected Ocean I, Ocean II, and Citi Bike inputs described above.

```sh
python3 diagnose_backfill.py writes "$BENCH_BUILD" "$DIAGNOSTIC_MODULES" \
    --ocean-i /tmp/ooi-trace.csv --ocean-ii /tmp/g1135-trace.csv --citi-bike /tmp/citibike-trace.csv \
    --trials 3 > results/redis-write-costs-arm64-trials.csv
python3 diagnose_backfill.py ranges "$BENCH_BUILD" "$DIAGNOSTIC_MODULES" \
    --timing-modules "$REPLAY_MODULES" --fixed-scratch-modules "$FIXED_SCRATCH_MODULES" \
    --citi-bike /tmp/citibike-trace.csv --trials 6 > results/redis-citibike-range-diagnostics-arm64-trials.csv
```

The write runner uses a fresh Redis process per workload and layout. It counts writes and costs for both series. Insertion depth is the number of samples after the insertion point in the actual target chunk after any split. The depth histogram covers all writes with bins for 0, 1–7, 8–31, 32–127, 128–511, 512–2,047, 2,048–8,191, 8,192–16,383, and 16,384 or more samples. Subtract append counts from the first bin to obtain the distribution for historical writes. The occupancy histogram describes occupied slots divided by reserved slots immediately before each insert, in ten-point percentage intervals with a separate bin for 100%. Insertion bytes count relocated samples or slotted identifiers and exclude the new record. Growth bytes count live entries copied when a backing vector changes capacity. Split bytes count records and metadata written to the successors plus one write per record in a rotated block that needs normalization. These are logical copy counts. Growth, new-chunk, and split timers cover the corresponding work inside the chunk adapter. `rss_delta` compares final process RSS with the empty-process reading before prefill. `series_bytes` is Redis's estimate for one series.

The range runner uses the same two-minute queries at every tenth write as the recorded Citi Bike replay. It then issues the same query bounds against the final series with its original chunk boundaries and against a sorted snapshot with identical boundaries across layouts. The matched snapshots use the same number of sample slots per chunk by adjusting the configured byte capacity for each layout. `TS.INFO DEBUG` verifies the boundaries, and the instrumented passes compare reply digests across layouts and both final snapshots. The diagnostic counters separate chunks visited, rows returned, search, result materialization, and temporary buffer growth. Requested scratch bytes sum the requested sizes of both arrays across resizes. The fixed-scratch control keeps the original 256 KiB replay and makes each query request the same initial 24,576-sample buffer. Use `build=timing` for uninstrumented performance and compare `instrumented` with `fixed-scratch` to evaluate the allocation control.

[Write-cost trials](results/redis-write-costs-arm64-trials.csv) · [Citi Bike range trials](results/redis-citibike-range-diagnostics-arm64-trials.csv)

### Bytes moved by insertion depth

This experiment calls the instrumented C++ chunk code directly. It sets the same 64 or 256 KiB budget and loads the same 3,072 or 12,288 samples into each layout. Each probe starts with a fresh chunk. The two prefill histories insert either in order or every other timestamp first, then fill the gaps. Each probe inserts exactly one timestamp at a chosen sorted rank. Insertion depth is the number of existing samples after that rank, with depth zero using the append path.

```sh
sh run_bytes_moved.sh > results/chunk-bytes-moved-arm64.csv
```

The harness checks that all three layouts return the same timestamps and values at each depth. It also checks that no probe grows or splits a chunk and that the packed and slotted controls relocate 16 and 2 bytes per sample in the suffix, respectively. Counts are logical destination bytes for existing samples or slot identifiers. They exclude the new sample, writes to pivot metadata, Redis command overhead, and hardware memory traffic. The write-cost replays above provide separate growth and split counters under longer workloads.

[Controlled depth sweep](results/chunk-bytes-moved-arm64.csv) · [Bytes moved versus depth](results/chunk-bytes-moved.png)
