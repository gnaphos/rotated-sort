"""Measure write costs and diagnose Citi Bike range reads in the matched Redis layouts."""

import argparse
import csv
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import sys
from time import perf_counter

from compare_backfill_patterns import KEYS, synthetic, trace_replay
from compare_redis_server import (
    batches, benchmark_server, encode, fields, info_map, load_series, series_info, verify,
)


LAYOUTS = ("packed", "rotated", "slotted")
SEEDS = (91, 271, 991, 2311, 5783, 7481)
SIZES = (64, 256)


def module_path(directory, layout):
    return directory / f"timeseries-replay-{layout}.so"


def verify_contents(client, samples):
    for key in KEYS:
        actual = [(ts, float(val)) for ts, val in client.cmd("TS.RANGE", key, "-", "+")]
        assert actual == samples, f"full range differs for {key}"


def chunk_boundaries(client):
    boundaries = []
    for key in KEYS:
        row = client.cmd("TS.INFO", key, "DEBUG")
        chunks = dict(zip(row[::2], row[1::2]))[b"Chunks"]
        chunks = [dict(zip(chunk[::2], chunk[1::2])) for chunk in chunks]
        boundaries.append(tuple((chunk[b"startTimestamp"], chunk[b"endTimestamp"], chunk[b"samples"])
                                for chunk in chunks))
    assert boundaries[0] == boundaries[1]
    return boundaries[0]


def diagnostics(client):
    section = info_map(client.cmd("INFO", "timeseries_chunk_replay"))
    result = {key.removeprefix("timeseries_"): int(value) for key, value in section.items()}
    assert "insert_count" in result, "build the module with RLS_BENCH_DIAGNOSTICS"
    return result


def counter_delta(client, before):
    after = diagnostics(client)
    return {field: after[field] - before[field] for field in before}


def process_memory(client, pid):
    rss = int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True)) * 1024
    used = int(info_map(client.cmd("INFO", "memory"))["used_memory"])
    return rss, used


def write_fixture(args, name, cap, seed):
    if name.startswith("synthetic-"):
        return synthetic(cap, 50, "scattered", name.removeprefix("synthetic-"), 0, seed)[1]
    path, prefill_count, ties = {
        "ocean-i": (args.ocean_i, 32768, "file-order"),
        "ocean-ii": (args.ocean_ii, 32758, "event-ascending"),
        "citi-bike": (args.citi_bike, 32768, "event-ascending"),
    }[name]
    return trace_replay(path, cap, 0, seed, prefill_count, ties, None)[1]


def write_costs(args):
    for trial, seed in enumerate(SEEDS[:args.trials], 1):
        for workload in ("ocean-i", "ocean-ii", "citi-bike", "synthetic-near", "synthetic-deep"):
            for kib in args.chunks:
                initial, arrivals, late, commands, writes = write_fixture(args, workload, kib * 64, seed)
                expected = sorted(initial + arrivals)
                offset = (trial - 1) % len(LAYOUTS)
                for layout in LAYOUTS[offset:] + LAYOUTS[:offset]:
                    with benchmark_server(args.root, "rotated", module_path(args.diagnostic_modules, layout)) as (client, _):
                        verify(client)
                        pid = int(info_map(client.cmd("INFO", "server"))["process_id"])
                        rss_empty, used_empty = process_memory(client, pid)
                        load_series(client, initial, kib * 1024, KEYS)
                        rss_prefill, used_prefill = process_memory(client, pid)
                        before = diagnostics(client)
                        client.run(commands)
                        counters = counter_delta(client, before)
                        rss_final, used_final = process_memory(client, pid)
                        assert counters["insert_count"] == writes
                        assert counters["historical_insert_count"] == late * len(KEYS)
                        assert sum(counters[f"depth_bin_{i}"] for i in range(9)) == writes
                        assert sum(counters[f"occupancy_bin_{i}"] for i in range(11)) == writes
                        assert counters["range_chunks"] == 0
                        verify_contents(client, expected)
                        chunks = chunk_boundaries(client)
                        series_bytes = series_info(client, KEYS[0])[b"memoryUsage"]
                    yield {
                        "trial": trial, "seed": seed, "workload": workload, "chunk_kib": kib, "layout": layout,
                        "writes": writes, "late_writes": late * len(KEYS), "chunks_per_series": len(chunks),
                        "series_bytes": series_bytes,
                        "rss_empty": rss_empty, "rss_prefill": rss_prefill, "rss_final": rss_final,
                        "rss_delta": rss_final - rss_empty, "redis_used_memory_delta": used_final - used_empty,
                        "redis_used_memory_prefill_delta": used_prefill - used_empty,
                        **counters,
                    }
                print(f"Write costs trial {trial}: {workload} {kib} KiB", file=sys.stderr, flush=True)


def replay_with_digest(client, commands):
    digest = sha256()
    for message, count in commands:
        client.sock.sendall(message)
        for _ in range(count):
            digest.update(repr(client.response()).encode("ascii") + b"\n")
    return digest.hexdigest()


def time_replay(client, commands, expected_reads, expected_writes, instrumented):
    before = diagnostics(client) if instrumented else None
    client.cmd("CONFIG", "RESETSTAT")
    started = perf_counter()
    if instrumented:
        digest = replay_with_digest(client, commands)
    else:
        client.run(commands)
        digest = ""
    elapsed = perf_counter() - started
    stats = info_map(client.cmd("INFO", "commandstats"))
    latency = info_map(client.cmd("INFO", "latencystats"))
    reads = fields(stats.get("cmdstat_ts.range"))
    writes = fields(stats.get("cmdstat_ts.add"))
    assert int(reads["calls"]) == expected_reads
    assert int(writes.get("calls", 0)) == expected_writes
    counters = counter_delta(client, before) if before is not None else {}
    if instrumented:
        assert counters["range_scratch_grows"] >= expected_reads, "missing range scratch instrumentation"
    return {
        "range_calls": expected_reads, "write_calls": expected_writes,
        "range_server_us": float(reads["usec_per_call"]),
        "range_p99_us": float(fields(latency.get("latency_percentiles_usec_ts.range"))["p99"]),
        "add_server_us": float(writes["usec_per_call"]) if expected_writes else "",
        "commands_per_second": (expected_reads + expected_writes) / elapsed if not instrumented else "",
        "reply_sha256": digest,
        **{field: counters.get(field, "") for field in
           ("range_chunks", "range_rows", "range_spans", "range_lookup_ns", "range_materialize_ns",
            "range_scratch_grows", "range_scratch_requested_bytes", "range_scratch_ns")},
    }


def matched_chunk_bytes(layout, capacity):
    if layout == "slotted":
        return capacity * 18
    if layout == "packed":
        return capacity * 16
    blocks = 0
    while blocks * (blocks + 3) // 2 < capacity:
        blocks += 1
    return capacity * 16 + blocks * struct.calcsize("P")


def range_costs(args):
    for trial, seed in enumerate(SEEDS[:args.trials], 1):
        for kib in args.chunks:
            windows = []
            _, params = trace_replay(args.citi_bike, kib * 64, 10, seed, 32768, "event-ascending", 120000,
                                     windows=windows)
            initial, arrivals, _, mixed, _ = params
            full = sorted(initial + arrivals)
            snapshot = tuple(batches(encode("TS.RANGE", key, start, end)
                                     for start, end in windows for key in KEYS))
            reads = len(windows) * len(KEYS)
            writes = len(arrivals) * len(KEYS)
            # Use the largest common slot count close to the slotted budget whose byte size is divisible by eight.
            capacity = kib * 1024 // 18 // 4 * 4
            shared_boundaries = tuple((block[0][0], block[-1][0], len(block))
                                      for start in range(0, len(full), capacity)
                                      if (block := full[start:start + capacity]))
            reply_digests = {}
            natural_boundaries = {}
            offset = (trial - 1) % len(LAYOUTS)
            builds = [("timing", args.timing_modules), ("instrumented", args.diagnostic_modules)]
            if args.fixed_scratch_modules and kib == 256:
                builds.append(("fixed-scratch", args.fixed_scratch_modules))
            for build, directory in builds:
                instrumented = build != "timing"
                for layout in LAYOUTS[offset:] + LAYOUTS[:offset]:
                    with benchmark_server(args.root, "rotated", module_path(directory, layout)) as (client, _):
                        verify(client)
                        load_series(client, initial, kib * 1024, KEYS)
                        mixed_result = time_replay(client, mixed, reads, writes, instrumented)
                        verify_contents(client, full)
                        natural = chunk_boundaries(client)
                        assert natural_boundaries.setdefault(layout, natural) == natural
                        cases = [("mixed", kib * 1024, natural, mixed_result)]
                        if build == "fixed-scratch":
                            assert mixed_result["range_scratch_grows"] == reads
                        else:
                            natural_result = time_replay(client, snapshot, reads, 0, instrumented)
                            cases.append(("natural-snapshot", kib * 1024, natural, natural_result))
                    if build != "fixed-scratch":
                        with benchmark_server(args.root, "rotated", module_path(directory, layout)) as (client, _):
                            fixed_bytes = matched_chunk_bytes(layout, capacity)
                            load_series(client, full, fixed_bytes, KEYS)
                            verify_contents(client, full)
                            assert chunk_boundaries(client) == shared_boundaries
                            fixed_result = time_replay(client, snapshot, reads, 0, instrumented)
                        cases.append(("matched-snapshot", fixed_bytes, shared_boundaries, fixed_result))
                    for mode, chunk_bytes, boundaries, result in cases:
                        if instrumented:
                            # Both final snapshots contain the same data and answer identical queries.
                            phase = "mixed" if mode == "mixed" else "snapshot"
                            digest = result["reply_sha256"]
                            assert reply_digests.setdefault(phase, digest) == digest, (phase, layout)
                        yield {
                            "trial": trial, "seed": seed, "chunk_kib": kib, "layout": layout, "mode": mode,
                            "build": build,
                            "configured_chunk_bytes": chunk_bytes, "chunks_per_series": len(boundaries),
                            "samples_per_chunk": "/".join(str(count) for _, _, count in boundaries),
                            "boundaries_sha256": sha256(repr(boundaries).encode("ascii")).hexdigest(),
                            **result,
                        }
            print(f"Citi Bike ranges trial {trial}: {kib} KiB", file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("writes", "ranges"))
    parser.add_argument("root", type=Path, help="benchmark root containing redis-core/src/redis-server")
    parser.add_argument("diagnostic_modules", type=Path)
    parser.add_argument("--timing-modules", type=Path)
    parser.add_argument("--fixed-scratch-modules", type=Path)
    parser.add_argument("--citi-bike", type=Path, required=True)
    parser.add_argument("--ocean-i", type=Path)
    parser.add_argument("--ocean-ii", type=Path)
    parser.add_argument("--chunks", nargs="+", type=int, choices=SIZES, default=SIZES)
    parser.add_argument("--trials", type=int, choices=range(1, len(SEEDS) + 1), default=3)
    args = parser.parse_args()
    args.root = args.root.resolve()
    args.diagnostic_modules = args.diagnostic_modules.resolve()
    if args.mode == "writes":
        if args.ocean_i is None or args.ocean_ii is None:
            parser.error("write measurements require --ocean-i and --ocean-ii")
        rows = write_costs(args)
    else:
        if args.timing_modules is None:
            parser.error("range measurements require --timing-modules")
        args.timing_modules = args.timing_modules.resolve()
        if args.fixed_scratch_modules is not None:
            args.fixed_scratch_modules = args.fixed_scratch_modules.resolve()
        rows = range_costs(args)
    first = next(rows)
    writer = csv.DictWriter(sys.stdout, fieldnames=first, lineterminator="\n")
    writer.writeheader()
    writer.writerow(first)
    for row in rows:
        writer.writerow(row)
        sys.stdout.flush()


if __name__ == "__main__":
    main()
