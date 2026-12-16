# Targeted Linux replay summary

**Complete CSV run: 54 rows; six paired trials per layout and case.**
Host identity and benchmark execution must be checked against the run's environment record. This tool checks CSV completeness and pairing.

## Absolute rates and costs

Entries are medians of six trial measurements. End-to-end command throughput includes scheduled reads; the writes/s column converts it using the prescribed command counts.

| Case | Layout | Thousand commands/s | Thousand writes/s | Server µs/write including reads | Add µs | Range µs | TS.INFO KiB/series |
|---|---|---:|---:|---:|---:|---:|---:|
| Ocean II writes | Packed | 55.9 | 55.9 | 12.295 | 12.300 | — | 1217.5 |
| Ocean II writes | Rotated | 79.7 | 79.7 | 6.469 | 6.470 | — | 1076.9 |
| Ocean II writes | Slotted | 83.6 | 83.6 | 5.797 | 5.800 | — | 1377.1 |
| Citi Bike writes | Packed | 102.1 | 102.1 | 3.575 | 3.575 | — | 1026.6 |
| Citi Bike writes | Rotated | 100.7 | 100.7 | 3.758 | 3.755 | — | 1283.9 |
| Citi Bike writes | Slotted | 101.5 | 101.5 | 3.607 | 3.605 | — | 1283.1 |
| Citi Bike mixed (R10) | Packed | 57.3 | 52.0 | 8.399 | 3.740 | 46.635 | 1026.6 |
| Citi Bike mixed (R10) | Rotated | 64.3 | 58.4 | 6.229 | 3.910 | 23.205 | 1283.9 |
| Citi Bike mixed (R10) | Slotted | 64.1 | 58.3 | 6.110 | 3.815 | 22.880 | 1283.1 |

TS.INFO values are allocation estimates for one series, not process RSS. The add and range columns summarize each trial's mean server time per call.

## Paired speed gains

Each gain is calculated within a trial before taking the median. Positive values favour the candidate. Server gains invert total server cost per write, including reads. These are not ratios of the displayed median rates.

| Case | Candidate / baseline | Median end-to-end gain | Paired IQR | Paired range | Wins / ties / losses | Median server gain |
|---|---|---:|---:|---:|---:|---:|
| Ocean II writes | Rotated / Packed | +41.8% | +37.6% to +46.1% | +36.9% to +50.9% | 6 / 0 / 0 | +89.1% |
| Ocean II writes | Slotted / Packed | +48.6% | +47.5% to +50.5% | +45.2% to +96.3% | 6 / 0 / 0 | +109.5% |
| Ocean II writes | Slotted / Rotated | +5.4% | +0.4% to +8.1% | -1.4% to +42.2% | 4 / 0 / 2 | +12.9% |
| Citi Bike writes | Rotated / Packed | -2.1% | -3.1% to -0.3% | -4.1% to +2.3% | 2 / 0 / 4 | -4.5% |
| Citi Bike writes | Slotted / Packed | -0.6% | -1.7% to -0.4% | -12.8% to -0.3% | 0 / 0 / 6 | -1.2% |
| Citi Bike writes | Slotted / Rotated | +0.9% | -2.0% to +2.7% | -12.9% to +3.7% | 4 / 0 / 2 | +3.1% |
| Citi Bike mixed (R10) | Rotated / Packed | +12.5% | +5.3% to +13.2% | +2.3% to +21.5% | 6 / 0 / 0 | +34.3% |
| Citi Bike mixed (R10) | Slotted / Packed | +9.9% | +3.8% to +13.8% | -0.2% to +19.5% | 5 / 0 / 1 | +28.4% |
| Citi Bike mixed (R10) | Slotted / Rotated | -0.3% | -2.2% to +1.0% | -9.2% to +3.4% | 3 / 0 / 3 | +0.9% |

IQRs use inclusive linear interpolation. Six paired gains, their range, and win counts describe these repeats; they are not confidence intervals or a significance test. JSON output retains every pair for both metrics.

## Expected workload counts

Counts below follow the pinned protocol; the CSV does not independently record call counts. The benchmark driver checks actual call counts and final contents before emitting a result row.

| Case | Writes across two series | Range calls | Total commands |
|---|---:|---:|---:|
| Ocean II writes | 65,556 | 0 | 65,556 |
| Citi Bike writes | 65,536 | 0 | 65,536 |
| Citi Bike mixed (R10) | 65,536 | 6,554 | 72,090 |

## Input result files

- `ocean-ii-linux-trials.csv`: 18 rows; SHA-256 `f6cf62a9e7da16eaf4820ab8fa8757dd4b15ca7abe5ea207f8cd62ada85baae2`.
- `citibike-linux-trials.csv`: 36 rows; SHA-256 `fb098a0c3c38e29f193b97eb7c5e3b71b6d966e85ec9956548eb1e251a79a369`.
