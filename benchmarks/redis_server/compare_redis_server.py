"""Compare uncompressed layouts inside a pinned local Redis server."""

import argparse
from contextlib import contextmanager
import csv
from itertools import islice
import os
from pathlib import Path
import random
import socket
from statistics import median
import subprocess
import sys
from time import perf_counter, sleep

KEYS = tuple(f"bench:{i}" for i in range(12))
PIPELINE = 128
PADDING = 65536


def encode(*args):
    fields = [str(arg).encode() for arg in args]
    return b"*%d\r\n" % len(fields) + b"".join(b"$%d\r\n%s\r\n" % (len(field), field) for field in fields)


class Client:
    def __init__(self, sock):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(15)
        try:
            self.sock.connect(str(sock))
        except OSError:
            self.sock.close()
            raise
        self.file = self.sock.makefile("rb")

    def close(self):
        self.file.close()
        self.sock.close()

    def response(self):
        text = self.file.readline()
        if not text:
            raise EOFError("Redis closed its connection")
        code, data = text[:1], text[1:-2]
        if code == b":":
            return int(data)
        if code == b"+":
            return data
        if code == b"-":
            raise RuntimeError(data.decode(errors="replace"))
        if code == b"$":
            size = int(data)
            if size == -1:
                return None
            value = self.file.read(size)
            if len(value) != size or self.file.read(2) != b"\r\n":
                raise EOFError("Incomplete Redis response")
            return value
        if code == b"*":
            count = int(data)
            return None if count == -1 else [self.response() for _ in range(count)]
        raise ValueError(f"unsupported response type {code!r}")

    def cmd(self, *args):
        self.sock.sendall(encode(*args))
        return self.response()

    def run(self, batches):
        for message, size in batches:
            self.sock.sendall(message)
            for _ in range(size):
                self.response()


def batches(commands):
    source = iter(commands)
    while batch := list(islice(source, PIPELINE)):
        yield b"".join(batch), len(batch)


def fixture(cap, percent, range_every, exact=False, *, keys=KEYS, prefill=None, writes=None, seed=91):
    data_random = random.Random(seed)
    query_random = random.Random(seed + 87)
    initial_count = cap // 2 if prefill is None else prefill
    initial = [(i * PADDING, i * 0.25) for i in range(1, initial_count + 1)]
    first = initial_count + 1
    last = cap * 95 // 100 + 1 if writes is None else first + writes
    if exact:
        indices = list(range(first, last))
        random.Random(seed + 840).shuffle(indices)
        late_indices = set(indices[:round(len(indices) * percent / 100)])
    used = {ts for ts, _ in initial}
    tail = initial[-1][0]
    arrivals = []
    actual_late = 0
    for i in range(first, last):
        late = i in late_indices if exact else data_random.randrange(100) < percent
        if late:
            ts = data_random.randrange(1, tail)
            while ts in used:
                ts = data_random.randrange(1, tail)
            actual_late += 1
        else:
            tail += PADDING
            ts = tail
        used.add(ts)
        arrivals.append((ts, i * 0.25))
    commands = []
    read_frontier = tail if prefill is None else initial[-1][0]
    for i, (ts, value) in enumerate(arrivals):
        for key in keys:
            commands.append(encode("TS.ADD", key, ts, value))
        if range_every and i % range_every == 0:
            start = query_random.randrange(0, read_frontier)
            for key in keys:
                commands.append(encode("TS.RANGE", key, start, start + (32 if range_every > 1 else 128) * PADDING))
    return initial, arrivals, actual_late, tuple(batches(commands)), len(commands)


def info_map(blob):
    result = {}
    for line in blob.decode().splitlines():
        if ":" in line and not line.startswith("#"):
            key, value = line.split(":", 1)
            result[key] = value
    return result


def fields(text):
    if text is None:
        return {}
    return dict(part.split("=", 1) for part in text.split(",") if "=" in part)


def replay_counters(client):
    values = info_map(client.cmd("INFO", "timeseries_chunk_replay"))
    return tuple(int(values[key]) for key in ("timeseries_buffer_growths", "timeseries_chunk_splits"))


def series_info(client, key):
    row = client.cmd("TS.INFO", key)
    return dict(zip(row[::2], row[1::2]))


def verify(client, encoding="UNCOMPRESSED"):
    name = "verification"
    client.cmd("TS.CREATE", name, "ENCODING", encoding, "CHUNK_SIZE", 64, "DUPLICATE_POLICY", "LAST")
    expect = {}
    for ts in range(100, 0, -1):
        assert client.cmd("TS.ADD", name, ts, ts / 4) == ts
        expect[ts] = ts / 4
    client.cmd("TS.ADD", name, 9, -4.25)
    expect[9] = -4.25
    assert client.cmd("TS.DEL", name, 3, 7) == 5
    for ts in range(3, 8):
        del expect[ts]
    result = sorted(expect.items())
    assert [(ts, float(v)) for ts, v in client.cmd("TS.RANGE", name, "-", "+")] == result
    assert [(ts, float(v)) for ts, v in client.cmd("TS.REVRANGE", name, 10, 32)] == [
        item for item in reversed(result) if 10 <= item[0] <= 32
    ]
    assert series_info(client, name)[b"totalSamples"] == len(result)
    client.cmd("DEL", name)


def load_series(client, initial, chunk_bytes, keys, encoding="UNCOMPRESSED"):
    for key in keys:
        client.cmd("DEL", key)
        assert client.cmd("TS.CREATE", key, "ENCODING", encoding, "CHUNK_SIZE", chunk_bytes) == b"OK"
    for start in range(0, len(initial), 128):
        batch = initial[start : start + 128]
        for key in keys:
            args = [item for ts, value in batch for item in (key, ts, value)]
            response = client.cmd("TS.MADD", *args)
            assert response == [ts for ts, _ in batch]


def measure(client, cap, params, *, keys=KEYS, multichunk=False, counters=False, verify_all=False,
            encoding="UNCOMPRESSED"):
    initial, arrivals, actual_late, commands, count = params
    load_series(client, initial, cap * 16, keys, encoding)
    initial_counters = replay_counters(client) if counters else ()
    client.cmd("CONFIG", "RESETSTAT")
    clock = perf_counter()
    client.run(commands)
    elapsed = perf_counter() - clock

    stats = info_map(client.cmd("INFO", "commandstats"))
    latency = info_map(client.cmd("INFO", "latencystats"))
    adds = fields(stats.get("cmdstat_ts.add"))
    ranges = fields(stats.get("cmdstat_ts.range"))
    add_latency = fields(latency.get("latency_percentiles_usec_ts.add"))
    range_latency = fields(latency.get("latency_percentiles_usec_ts.range"))
    if int(adds["calls"]) != len(keys) * len(arrivals) or int(ranges.get("calls", "0")) != count - int(adds["calls"]):
        raise AssertionError(f"wrong workload counts: {adds}, {ranges}, {count}")
    expected = sorted(initial + arrivals)
    for key in keys if verify_all else keys[:1]:
        observed = [(ts, float(value)) for ts, value in client.cmd("TS.RANGE", key, "-", "+")]
        if observed != expected:
            raise AssertionError(f"full sorted range differed for {key}")
    memories = [series_info(client, key) for key in keys]
    assert all(info[b"totalSamples"] == len(expected) for info in memories)
    assert all(info[b"chunkType"] == encoding.lower().encode() and info[b"chunkSize"] == cap * 16
               for info in memories)
    chunk_counts = [info[b"chunkCount"] for info in memories]
    if encoding == "UNCOMPRESSED":
        assert all((chunks > 1 if multichunk else chunks == 1) for chunks in chunk_counts)
    result = [
        100 * actual_late / len(arrivals), count / elapsed, float(adds["usec_per_call"]),
        float(ranges.get("usec_per_call", 0)), float(add_latency.get("p99", 0)),
        float(range_latency.get("p99", 0)), median(info[b"memoryUsage"] for info in memories),
    ]
    if multichunk:
        combined_us = int(adds["usec"]) + int(ranges.get("usec", "0"))
        result.extend((combined_us / int(adds["calls"]), median(chunk_counts)))
    if counters:
        result.extend(final - initial for initial, final in zip(initial_counters, replay_counters(client)))
    return result


@contextmanager
def benchmark_server(root, layout, module_file=None):
    directory = root / "server"
    directory.mkdir(exist_ok=True)
    sock = directory / "bench.sock"
    sock.unlink(missing_ok=True)
    module = module_file or root / ("timeseries-stock.so" if layout == "stock" else "timeseries-experimental.so")
    env = {**os.environ, "RLS_BENCH_LAYOUT": layout}
    with (directory / f"{layout}.log").open("a") as log:
        server = subprocess.Popen(
            [str(root / "redis-core/src/redis-server"), "--port", "0", "--unixsocket", str(sock), "--unixsocketperm", "700",
             "--save", "", "--appendonly", "no", "--dir", str(directory), "--loadmodule", str(module)],
            env=env, stdout=log, stderr=log,
        )
        client = None
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError(f"Redis startup failed, see {log.name}")
                try:
                    client = Client(sock)
                except (FileNotFoundError, ConnectionRefusedError):
                    sleep(0.05)
                    continue
                break
            if client is None:
                raise RuntimeError("Redis did not open its Unix socket")
            assert client.cmd("PING") == b"PONG"
            client.cmd("CONFIG", "SET", "latency-tracking", "yes")
            yield client, sock
        finally:
            if client is not None:
                client.close()
            server.terminate()
            server.wait(timeout=10)


def run_backend(root, layout, diagnostics, tasks, reports):
    with benchmark_server(root, layout) as (client, _):
        verify(client)
        if diagnostics:
            print(layout, "correctness passed", flush=True)
        for key, params in tasks.items():
            cap, _, _ = key
            reports[key, layout].append(measure(client, cap, params))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--trials-csv", type=Path)
    parser.add_argument("--sweep", action="store_true", help="compare rotation with binary search across late-arrival rates")
    parser.add_argument("--trials", type=int, default=3)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    root = args.build_root.resolve()
    names = ["stock", "packed", "rotated"]
    if args.verify:
        for name in names:
            run_backend(root, name, True, {}, {})
        raise SystemExit
    specs = [(4096, 1, 0), (4096, 10, 0), (4096, 50, 0), (4096, 10, 10), (4096, 10, 1)]
    if args.sweep:
        names = ["packed", "rotated"]
        rates = (0, 1, 2, 3, 5, 7, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100)
        specs = [(4096, rate, every) for every in (0, 10) for rate in rates]
        specs += [(4096, rate, 1) for rate in (0, 10, 25, 50, 75, 100)]
    tasks = {spec: fixture(*spec, exact=args.sweep) for spec in specs}
    reports = {(spec, name): [] for spec in specs for name in names}
    writer = csv.writer(sys.stdout, lineterminator="\n")
    columns = ("chunk_kib", "requested_late_pct", "range_every_inserts", "layout", "actual_late_pct",
               "commands_per_second", "add_server_us", "range_server_us", "add_p99_us", "range_p99_us",
               "bytes_per_series")
    writer.writerow(columns)
    sys.stdout.flush()
    for trial in range(args.trials):
        if args.sweep:
            order = list(tasks)
            random.Random(91 + trial).shuffle(order)
            tasks = {key: tasks[key] for key in order}
        for offset in range(len(names)):
            name = names[(trial + offset) % len(names)]
            run_backend(root, name, False, tasks, reports)
            print(f"completed trial {trial + 1} for {name}", file=sys.stderr, flush=True)
    for (spec, name), trials in reports.items():
        cap, percent, every = spec
        writer.writerow([cap * 16 // 1024, percent, every, name, *[f"{median(vals):.3f}" for vals in zip(*trials)]])
    if args.trials_csv:
        with args.trials_csv.open("w", newline="") as stream:
            trial_writer = csv.writer(stream, lineterminator="\n")
            trial_writer.writerow(("trial", *columns))
            for ((cap, percent, every), name), trials in reports.items():
                for trial, values in enumerate(trials, start=1):
                    trial_writer.writerow([trial, cap * 16 // 1024, percent, every, name, *values])
