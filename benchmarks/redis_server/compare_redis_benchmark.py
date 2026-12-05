"""Compare layouts with the Redis project's redis-benchmark client."""

import argparse
import csv
import subprocess
import sys

from pathlib import Path

from compare_redis_server import benchmark_server, fields, info_map, series_info, verify


SAMPLES = 90_000
ADD_REQUESTS = 100_000


def benchmark(root, sock, *arguments):
    tool = root / "redis-core/src/redis-benchmark"
    result = subprocess.run(
        [str(tool), "-s", str(sock), "--csv", "--precision", "3", "--seed", "91", *arguments],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode:
        raise RuntimeError(f"redis-benchmark failed: {result.stderr or result.stdout}")
    rows = list(csv.DictReader(result.stdout.splitlines()))
    if not rows or any(float(row["rps"]) <= 0 for row in rows):
        raise RuntimeError(f"Unexpected redis-benchmark reply: {result.stdout}\n{result.stderr}")
    return rows


def configure_series(client, key, encoding, chunk_size):
    client.cmd("DEL", key)
    assert client.cmd("TS.CREATE", key, "ENCODING", encoding, "CHUNK_SIZE", chunk_size) == b"OK"


def random_add(root, client, sock, encoding, chunk_size):
    key = "bench:random"
    configure_series(client, key, encoding, chunk_size)
    client.cmd("CONFIG", "RESETSTAT")
    add, = benchmark(root, sock, "-r", "100000000", "-n", str(ADD_REQUESTS),
                     "TS.ADD", key, "1__rand_int__", "1.25", "ON_DUPLICATE", "LAST")
    details = fields(info_map(client.cmd("INFO", "commandstats"))["cmdstat_ts.add"])
    count = int(details["calls"])
    assert ADD_REQUESTS <= count < ADD_REQUESTS + 50
    assert int(details["failed_calls"]) == 0
    samples = client.cmd("TS.RANGE", key, "-", "+")
    times = [time for time, value in samples if float(value) == 1.25]
    assert count - 200 <= len(times) == len(samples) == len(set(times))
    assert times == sorted(times)
    info = series_info(client, key)
    assert len(times) == info[b"totalSamples"]
    client.cmd("DEL", key)
    return add, details, info, times


def range_fixture(client, key):
    # Deterministic 10-second telemetry with small changes between samples.
    initial_time = 1_720_000_000_000
    data = [(initial_time + i * 10_000, 8 + (i % 320) / 8) for i in range(SAMPLES)]
    for offset in range(0, len(data), 512):
        points = data[offset:offset + 512]
        arguments = [arg for time, value in points for arg in (key, time, value)]
        assert client.cmd("TS.MADD", *arguments) == [time for time, _ in points]
    reply = client.cmd("TS.RANGE", key, "-", "+")
    assert [(time, float(value)) for time, value in reply] == data


def run(root, layout, range_requests):
    with benchmark_server(root, layout) as (client, sock):
        rows = benchmark(root, sock, "-t", "set,get,zadd", "-r", "100000", "-n", "100000")
        for row in rows:
            yield "core", "", row, None
        if layout == "stock":
            encodings = (("COMPRESSED", 4096), ("UNCOMPRESSED", 65536))
        else:
            encodings = (("UNCOMPRESSED", 65536),)
        for encoding, size in encodings:
            add, _, info, _ = random_add(root, client, sock, encoding, size)
            yield "random-add", f"{encoding.lower()}-{size // 1024}KiB", add, info[b"totalSamples"]

            range_key = "ts"
            configure_series(client, range_key, encoding, size)
            range_fixture(client, range_key)
            scan, = benchmark(root, sock, "-c", "16", "--threads", "2", "-P", "1", "-n", str(range_requests),
                              "TS.RANGE", range_key, "-", "+")
            yield "full-range", f"{encoding.lower()}-{size // 1024}KiB", scan, SAMPLES


def compare_growth(root, growth_module, trials):
    layouts = ("stock", "packed", "rotated", "rotated-batched")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("trial", "layout", "rps", "server_us_per_add", "p99_ms", "sample_count", "chunk_count", "reported_bytes"))
    reference = None
    for trial in range(trials):
        for offset in range(len(layouts)):
            layout = layouts[(trial + offset) % len(layouts)]
            if layout == "rotated-batched":
                backend, module = "rotated", growth_module
            else:
                backend, module = layout, None
            with benchmark_server(root, backend, module) as (client, sock):
                verify(client)
                add, details, info, times = random_add(root, client, sock, "UNCOMPRESSED", 65536)
            if reference is None:
                reference = times
            assert times == reference, f"Backfill differs for {layout} in trial {trial + 1}"
            writer.writerow((trial + 1, layout, add["rps"], details["usec_per_call"], add["p99_latency_ms"],
                             len(times), info[b"chunkCount"], info[b"memoryUsage"]))
        sys.stdout.flush()
        print(f"completed growth trial {trial + 1}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--range-requests", type=int, default=320)
    parser.add_argument("--growth-module", type=Path, help="compare a rebuilt module with the original on backfill")
    args = parser.parse_args()
    if args.trials < 1 or args.range_requests < 16:
        parser.error("Use at least one trial and at least 16 range requests")
    if args.growth_module:
        compare_growth(args.build_root.resolve(), args.growth_module.resolve(), args.trials)
        raise SystemExit

    layouts = ("stock", "packed", "rotated")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("trial", "layout", "workload", "storage", "test", "rps", "p50_ms", "p99_ms", "sample_count"))
    for trial in range(args.trials):
        for offset in range(len(layouts)):
            layout = layouts[(trial + offset) % len(layouts)]
            for workload, storage, row, count in run(args.build_root.resolve(), layout, args.range_requests):
                writer.writerow((trial + 1, layout, workload, storage, row["test"], row["rps"], row["p50_latency_ms"],
                                 row["p99_latency_ms"], count))
                sys.stdout.flush()
            print(f"completed trial {trial + 1} for {layout}", file=sys.stderr, flush=True)
