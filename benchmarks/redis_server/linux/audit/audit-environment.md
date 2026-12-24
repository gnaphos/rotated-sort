# Linux replay environment

Run: `run-20261216T063046Z-4w34nb6s`, under `../results/`.

Sources: `environment-before.json`, `environment-after.json`, `provenance/build-manifest.json`, `provenance/verification.json`, `run-manifest.json` and the Redis logs in that result directory.

## Platform and protocol

| Item | Recorded value |
|---|---|
| Processor | Intel Xeon D-1521, nominal 2.40 GHz; one socket, four physical cores, eight logical CPUs, SMT enabled |
| Memory and NUMA | 31.241 GiB OS-visible memory; one NUMA node; 6 MiB last-level cache |
| OS | Ubuntu 24.04.4 LTS; kernel `6.8.0-124-generic`; x86-64 |
| Virtualization | `systemd-detect-virt` reports `none`; no virtualization detected |
| CPU allocation | CPUs 0–7 allowed; inherited affinity; no separate client/server pinning or isolated CPUs |
| Frequency | `intel_cpufreq`, `schedutil`, 0.8–2.7 GHz allowed range; `intel_pstate` passive mode; turbo enabled |
| Software | GCC/G++ 13.3.0; CPython 3.12.3; glibc 2.39; Redis 8.10.1 with reported jemalloc 5.3.0; RedisTimeSeries 8.10.0 |
| Bridge flags | `-std=gnu++20 -O3 -DNDEBUG -fPIC` |
| Cases | Ocean II writes; Citi Bike writes and R10 with 120,000 ms windows; 256 KiB chunks, three matched layouts, six paired trials |
| Server operation | Private Unix socket, TCP disabled, RDB saves and AOF disabled; prefill and correctness checks excluded from timing |

Each layout/trial starts a fresh Redis process. The two Citi Bike cases share that process, with deletion and prefill between cases. Repeats use the same recorded write trace; seeds vary query windows and execution order. The virtualization check is a detection result rather than a hardware attestation.

## Build identities and execution

| Component | Recorded revision |
|---|---|
| Research code | `0dcfe6556e6e26b5e7a175f4f8d7d54af8c72519` |
| Redis | `3399357e7c17b668289386b8a15a3037bc4527b1` |
| RedisTimeSeries | `66f6f219913c1fdc6a6669ca839ea06313fb9ba1` |

All 12 recorded benchmark Python hashes match the pinned research source. Five executable/module hashes agree across the run manifest, build manifest and environment records. The four module hashes also match the successful verification record. Verification covers stock compressed and uncompressed storage, the three layout-capacity fingerprints, batched growth and ordered contents. The records do not include executable binaries or full compilation logs for a separate rebuild.

Each of the two Redis logs records 18 starts, intended module loads, ready messages and normal exits: 36 processes in total, with six per layout for each dataset. Progress logs cover all six trials, and the run exits with code zero.

The logged compressed/4 KiB settings are module defaults. The harness explicitly creates uncompressed 256 KiB series and checks their encoding and chunk size. Startup warnings concern memory overcommit and authentication; no allocation failure, crash, assertion or failed startup appears in the logs. The build manifest's `timed_experiments_run: false` describes the earlier build stage; the run manifest and timing logs record the subsequent experiments.

## Load and scheduling

The before/after snapshots span 140.321 seconds. `/proc/stat` records 135.40 CPU-seconds of non-idle execution, 981.01 CPU-seconds idle, 0.04 CPU-seconds of I/O wait and zero steal. The current cgroup accumulates 133.892 CPU-seconds, compared with 135.384 for the visible root cgroup; about 1.49 CPU-seconds occur outside the current group.

All visible non-root CPU quotas are unlimited, and throttling counters remain zero. One-minute load increases from 0.103 to 0.839. Available memory remains about 29.9 GiB, with zero swap use at both endpoints. These records support a lightly loaded run but cannot exclude another process within the same cgroup.

Frequency and placement were not controlled or sampled per trial. The snapshots therefore cannot assign individual timing changes to frequency, scheduling, cache effects or allocator state.

## Timing variation and scope

Two slotted observations affect both server cost and end-to-end throughput:

- Ocean II trial 2 records about 109.50 thousand writes/s and 4.803 server µs/write. The other five slotted trials record about 80.3–84.0 thousand writes/s and 5.71–6.07 µs/write.
- Citi Bike trial 5 records about 88.26 thousand writes/s and 4.76 server µs/add in the write-only case. The mixed case in the same process also has elevated add cost, about 5.14 µs.

Both observations are retained. Their input profiles and structural counts are consistent with the other trials, and no recorded failure explains them. They limit fine comparisons between slotted and rotated storage; the larger Ocean II rotated/packed gain remains positive in all six pairs.

The Linux mixed replay uses each layout's natural chunk history and scratch allocation. It does not repeat the common-scratch intervention, so the allocation mechanism remains established by the separate Apple Silicon controls. This Linux timing set also excludes process-RSS and moved-byte measurements.
