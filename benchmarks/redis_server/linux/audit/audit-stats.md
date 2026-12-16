# Linux replay statistics

Run: `run-20261216T063046Z-4w34nb6s`, under `../results/`.

The two timing CSVs contain all 54 expected rows, with six paired trials per layout and case. A separate Decimal calculation matches 927 numerical fields in the summary, including individual ratios, medians, quartiles, ranges, win counts, absolute rates and memory/count summaries. All 21 numerical rows in the Markdown summary also match.

`check_results.py` computes medians and inclusive linear-interpolation quartiles directly from the CSVs without importing the run summarizer. Detailed checks and individual-trial values are in `audit-data.json`.

## Paired throughput

Gains are medians of within-trial end-to-end throughput ratios. Positive values favour the first layout. IQR and range describe the six repeats and are not confidence intervals. There are no ties.

| Case | Comparison | Median gain | IQR | Range | Wins / losses |
|---|---|---:|---:|---:|---:|
| Ocean II writes | Rotated / packed | +41.8% | +37.6% to +46.1% | +36.9% to +50.9% | 6 / 0 |
| Ocean II writes | Slotted / packed | +48.6% | +47.5% to +50.5% | +45.2% to +96.3% | 6 / 0 |
| Ocean II writes | Slotted / rotated | +5.4% | +0.4% to +8.1% | −1.4% to +42.2% | 4 / 2 |
| Citi Bike writes | Rotated / packed | −2.1% | −3.1% to −0.3% | −4.1% to +2.3% | 2 / 4 |
| Citi Bike writes | Slotted / packed | −0.6% | −1.7% to −0.4% | −12.8% to −0.3% | 0 / 6 |
| Citi Bike writes | Slotted / rotated | +0.9% | −2.0% to +2.7% | −12.9% to +3.7% | 4 / 2 |
| Citi Bike mixed | Rotated / packed | +12.5% | +5.3% to +13.2% | +2.3% to +21.5% | 6 / 0 |
| Citi Bike mixed | Slotted / packed | +9.9% | +3.8% to +13.8% | −0.2% to +19.5% | 5 / 1 |
| Citi Bike mixed | Slotted / rotated | −0.3% | −2.2% to +1.0% | −9.2% to +3.4% | 3 / 3 |

Rotation improves deep Ocean II backfill throughput, has little write-only benefit on shallow Citi Bike insertions, and improves the Citi Bike mixed workload. This agrees with the workload contrast on Apple Silicon. CPU, OS, compiler and allocator configuration change together between the two platforms, so the different gain magnitudes do not isolate an architectural effect.

Server execution rate is the reciprocal of server cost per write, including scheduled reads. It differs from end-to-end command throughput:

| Case | Packed µs/write | Rotated µs/write | Slotted µs/write | Median paired rotated/packed server-rate gain |
|---|---:|---:|---:|---:|
| Ocean II writes | 12.295 | 6.469 | 5.797 | +89.1% |
| Citi Bike mixed | 8.399 | 6.229 | 6.110 | +34.3% |

These costs are medians of trial means. The Ocean II end-to-end gain remains +41.8%; its +89.1% server-rate gain measures a different part of the execution path. Total server cost is taken from the unrounded cumulative measurement rather than reconstructed from rounded add/range means.

## Unusual slotted trials

**Ocean II, trial 2, seed 271:** 109,504.6 writes/s, compared with 80,321.4–84,030.2 in the other five slotted trials. The paired packed rate is 55,797.4 writes/s, giving a +96.254% gain. Server cost is 4.803 µs/write, compared with 5.712–6.072 in the other five trials. The input profile, 1,410,184 reported bytes/series, six chunks/series, 628 growths and four splits are unchanged.

**Citi Bike, trial 5, seed 5783:** 88,256.2 writes/s, compared with 97,410.5–102,890.8 in the other five write-only slotted trials. The paired packed rate is 101,257.6 writes/s, giving a −12.840% gain. Server cost is 4.762 µs/write, compared with 3.583–4.034 elsewhere. In the mixed case, mean add time is 5.14 µs versus 3.75–4.21 in the other trials, while range time is 23.80 µs versus 22.77–23.08. Memory and structural counts are unchanged. The write-only and mixed cases share one process within each layout/trial; their slowdowns are therefore not independent observations.

All trials are retained. Neither observation has a recorded correctness failure, changed trace or counter discrepancy. The host used dynamic frequency scaling without dedicated CPU pinning, and the environment snapshots do not identify a specific cause for either timing.

A leave-one-out sensitivity calculation changes Ocean II slotted/packed from +48.622% to +48.520% when trial 2 is omitted, and Citi Bike write-only slotted/packed from −0.580% to −0.538% when trial 5 is omitted. These calculations do not replace the six-trial results. The smaller slotted/rotated differences are less stable: the Citi Bike mixed median ordering reverses under that omission, and the full six-pair comparison has three wins and three losses.

## Memory and structural counts

The following values are constant across all six repeats. Citi Bike ends with the same values in write-only and mixed modes. Memory and chunk counts are per series; growth and split counts cover timed writes across both series.

| Trace | Layout | Reported KiB/series | Chunks/series | Growths | Splits |
|---|---|---:|---:|---:|---:|
| Ocean II | Packed | 1,217.5 | 5 | 900 | 4 |
| Ocean II | Rotated | 1,076.9 | 5 | 614 | 4 |
| Ocean II | Slotted | 1,377.1 | 6 | 628 | 4 |
| Citi Bike | Packed | 1,026.6 | 4 | 4 | 0 |
| Citi Bike | Rotated | 1,283.9 | 5 | 6 | 0 |
| Citi Bike | Slotted | 1,283.1 | 5 | 4 | 0 |

On Ocean II, rotation's reported series memory is 11.55% below packed, and slotted is 27.87% above rotation. On Citi Bike, rotation and slotted are about 25% above packed. These are final `TS.INFO` allocation estimates, not process RSS or allocator residency.

## Protocol and provenance

The reported cases use a 256 KiB chunk budget, three matched layouts and six paired trials. Each projected trace contains 65,536 observations per series. Ocean II uses a 32,758-record prefill and writes alone; Citi Bike uses a 32,768-record prefill, with writes alone and a range every ten writes. Receipt ties are event-ascending, and mixed ranges span 120,000 ms. Command counts across both series are 65,556, 65,536 and 72,090 respectively; the mixed count includes 6,554 range calls.

The input traces match the locked hashes and separately reconstructed projections. All 12 recorded benchmark Python hashes match the pinned source. Five binary-hash records agree across the build, run and before/after environment records; four module verification records pass. The binaries themselves are not included, so these comparisons establish consistency of recorded identities rather than a separate rebuild.

This is one execution block on one Linux host, covering two traces at 256 KiB. The six repeats use the same write traces while varying query windows and execution order. Linux 64 KiB cases, Ocean I, process RSS, moved-byte counters and matched-boundary/common-scratch controls are outside this set. The mixed result measures the original query schedule and does not independently identify the allocation mechanism behind its range-time difference. The six descriptive repeats do not establish population-level significance or equivalence.
