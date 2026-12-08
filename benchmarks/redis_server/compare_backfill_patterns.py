"""Paired Redis Time Series replay with independently controlled lateness and bursts."""

import argparse
import csv
from math import isfinite
from pathlib import Path
import random
from statistics import median
import sys

from compare_redis_server import PADDING, batches, benchmark_server, encode, measure, verify


KEYS = ("backfill:0", "backfill:1")
LAG_BANDS = {"near": (1, 64), "deep": (4096, 8192)}
BURST_LENGTH = 64
HEADER = (
    "trial", "seed", "chunk_kib", "late_pct", "pattern", "lag_band", "range_every", "layout",
    "late_lag_p50", "late_lag_p95", "max_late_run", "actual_late_pct", "commands_per_second",
    "add_server_us", "range_server_us", "add_p99_us", "range_p99_us", "series_bytes",
    "server_us_per_write_including_reads", "chunks_per_series", "buffer_growths", "chunk_splits",
)


def pack_replay(initial, arrivals, range_every, seed, spacing=PADDING, range_width=None, *, windows=None):
    rng = random.Random(seed + 87)
    width = range_width if range_width is not None else (32 if range_every > 1 else 128) * spacing
    frontier = initial[-1][0]
    lags = []
    run = longest_run = 0
    commands = []
    for i, (ts, value) in enumerate(arrivals):
        if ts < frontier:
            lags.append((frontier - ts) / spacing)
            run += 1
            longest_run = max(longest_run, run)
        else:
            frontier = ts
            run = 0
        for key in KEYS:
            commands.append(encode("TS.ADD", key, ts, value))
        if range_every and i % range_every == 0:
            start = rng.randrange(initial[0][0], initial[-1][0] + 1)
            if windows is not None:
                windows.append((start, start + width))
            for key in KEYS:
                commands.append(encode("TS.RANGE", key, start, start + width))
    lags.sort()
    p95 = lags[(95 * len(lags) - 1) // 100] if lags else 0
    profile = (median(lags) if lags else 0, p95, longest_run)
    params = (initial, arrivals, len(lags), tuple(batches(commands)), len(commands))
    return profile, params


def late_positions(writes, count, pattern, rng):
    if pattern == "scattered":
        return set(rng.sample(range(writes), count))
    groups = list(range(0, count, BURST_LENGTH))
    nonlate = writes - count
    # Add long late runs at even ranks among nonlate writes, with an independent random phase.
    phase = rng.random()
    result = set()
    for index, used in enumerate(groups):
        start = used + int(nonlate * (index + phase) / len(groups))
        result.update(range(start, start + min(BURST_LENGTH, count - used)))
    return result


def synthetic(cap, percent, pattern, lag_band, range_every, seed):
    count = max(3 * cap, LAG_BANDS["deep"][1] + 1)
    initial = [(i * PADDING, i / 4) for i in range(1, count + 1)]
    tail = initial[-1][0]
    writes = min(2 * cap, 12288)
    positions = late_positions(writes, round(writes * percent / 100), pattern, random.Random(seed + 17))
    distance_rng = random.Random(seed + 43)
    min_lag, max_lag = LAG_BANDS[lag_band]
    late_stamps = set()
    arrivals = []
    for i in range(writes):
        if i in positions:
            while True:
                offset = distance_rng.randrange(min_lag * PADDING, max_lag * PADDING)
                ts = tail - offset
                if ts not in late_stamps and ts % PADDING:
                    break
            late_stamps.add(ts)
        else:
            tail += PADDING
            ts = tail
        arrivals.append((ts, (count + i + 1) / 4))
    profile, params = pack_replay(initial, arrivals, range_every, seed)
    assert params[2] == len(positions)
    return profile, params


def trace_replay(path, cap, range_every, seed, prefill, receipt_ties, range_ms, *, windows=None):
    with path.open(newline="") as source:
        reader = csv.DictReader(source)
        columns = set(reader.fieldnames or ())
        if {"arrival_time_us", "event_time_us"} <= columns:
            unit, units_per_ms = "us", 1000
        elif {"arrival_time_ms", "event_time_ms"} <= columns:
            unit, units_per_ms = "ms", 1
        else:
            raise ValueError("trace must contain matching event_time and arrival_time columns in ms or us")
        rows = []
        for row in reader:
            value = float(row["value"]) if "value" in row else None
            if value is not None and not isfinite(value):
                raise ValueError("trace sample values must be finite")
            rows.append((int(row[f"arrival_time_{unit}"]), int(row[f"event_time_{unit}"]), value))
    if receipt_ties == "event-ascending":
        rows.sort(key=lambda row: row[:2])
    else:
        rows.sort(key=lambda row: row[0])
    take = 2 * cap if prefill is None else prefill
    if prefill is None and len(rows) < 3 * cap:
        raise ValueError("the trace needs at least three chunks of records for this chunk budget")
    if not 0 < take < len(rows) or len(rows) <= cap:
        raise ValueError("the trace must exceed one chunk and include both prefill and timed records")
    base = min(event for _, event, _ in rows)
    tie_stride = len(rows) + 1
    stamped = [((event - base) * tie_stride + i, i / 4 if value is None else value)
               for i, (_, event, value) in enumerate(rows)]
    if stamped and max(ts for ts, _ in stamped) > (1 << 63) - 1:
        raise ValueError("encoded timestamps exceed Redis's signed range")
    event_times = sorted({event for _, event, _ in rows})
    spacing = median(b - a for a, b in zip(event_times, event_times[1:])) if len(event_times) > 1 else 1
    width = range_ms * units_per_ms * tie_stride if range_ms is not None else None
    return pack_replay(sorted(stamped[:take]), stamped[take:], range_every, seed, int(spacing) * tie_stride, width,
                       windows=windows)


def run(args):
    layouts = [
        ("stock", "stock", None, "UNCOMPRESSED"),
        ("stock-compressed", "stock", None, "COMPRESSED"),
        ("packed-batched", "rotated", args.modules / "timeseries-replay-packed.so", "UNCOMPRESSED"),
        ("rotated-batched", "rotated", args.modules / "timeseries-replay-rotated.so", "UNCOMPRESSED"),
        ("slotted-batched", "rotated", args.modules / "timeseries-replay-slotted.so", "UNCOMPRESSED"),
    ]
    if args.layouts:
        layouts = [layout for layout in layouts if layout[0] in args.layouts]
    elif not args.include_compressed:
        layouts = [layout for layout in layouts if layout[0] != "stock-compressed"]
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(HEADER)
    for trial in range(args.trials):
        seed = (91, 271, 991, 2311, 5783, 7481)[trial % 6]
        workloads = []
        for kib in args.chunks:
            cap = kib * 64
            for every in args.range_every:
                if args.trace:
                    for ties in args.receipt_ties:
                        profile, params = trace_replay(args.trace, cap, every, seed, args.trace_prefill, ties,
                                                       args.trace_range_ms)
                        workloads.append(((kib, "observed", f"trace-{ties}", "observed", every), profile, params))
                    continue
                for percent in args.late:
                    for pattern in args.patterns:
                        for band in args.bands:
                            profile, params = synthetic(cap, percent, pattern, band, every, seed)
                            workloads.append(((kib, percent, pattern, band, every), profile, params))
        random.Random(seed).shuffle(workloads)
        rotation = trial % len(layouts)
        for name, backend, module, encoding in layouts[rotation:] + layouts[:rotation]:
            with benchmark_server(args.root, backend, module) as (client, _):
                verify(client, encoding)
                for case, profile, params in workloads:
                    metrics = measure(client, case[0] * 64, params, keys=KEYS, multichunk=True,
                                      counters=module is not None, verify_all=True, encoding=encoding)
                    if module is None:
                        metrics.extend(("", ""))
                    writer.writerow((trial + 1, seed, *case, name, *profile, *metrics))
            sys.stdout.flush()
            print(f"Trial {trial + 1} complete for {name} ({len(workloads)} cases)", file=sys.stderr, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="benchmark build root with redis-core and stock module")
    parser.add_argument("modules", type=Path, help="folder containing the three matched replay modules")
    parser.add_argument("--trials", type=int, default=4)
    parser.add_argument("--chunks", type=int, nargs="+", choices=(4, 64, 256), default=(64, 256))
    parser.add_argument("--late", type=int, nargs="+", choices=range(101), default=(10, 50))
    parser.add_argument("--range-every", type=int, nargs="+", choices=(0, 1, 10), default=(0, 10))
    parser.add_argument("--patterns", nargs="+", choices=("scattered", "burst"), default=("scattered", "burst"))
    parser.add_argument("--bands", nargs="+", choices=LAG_BANDS, default=tuple(LAG_BANDS))
    parser.add_argument("--layouts", nargs="+", choices=("stock", "stock-compressed", "packed-batched",
                                                        "rotated-batched", "slotted-batched"))
    parser.add_argument("--include-compressed", action="store_true", help="include stock Redis compressed chunks")
    parser.add_argument("--trace", type=Path, help="CSV with integer event_time and arrival_time columns in _ms or _us")
    parser.add_argument("--trace-prefill", type=int, help="fixed warm-up size in observations per series")
    parser.add_argument("--trace-range-ms", type=int, help="range-query width in original trace milliseconds")
    parser.add_argument("--receipt-ties", nargs="+", choices=("file-order", "event-ascending"), default=("file-order",),
                        help="orderings to replay among records with identical receipt timestamps")
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    if args.trace_range_ms is not None and args.trace_range_ms < 1:
        parser.error("--trace-range-ms must be positive")
    args.root = args.root.resolve()
    args.modules = args.modules.resolve()
    run(args)
