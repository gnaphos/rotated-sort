"""Summarize paired throughput gains for the late-arrival chart."""

import argparse
import csv
from collections import defaultdict
import json
from pathlib import Path
from statistics import median, quantiles


RESULTS = Path(__file__).with_name("results")


def read_rows(file_name):
    with (RESULTS / file_name).open(newline="") as stream:
        return list(csv.DictReader(stream))


def native_gains(rows):
    gains = defaultdict(list)
    for row in rows:
        point = int(row["range_every_inserts"]), float(row["actual_late_pct"])
        speedup = float(row["binary_packed_ns"]) / float(row["rotated_ns"])
        gains[point].append(100 * (speedup - 1))
    return gains


def redis_gains(rows):
    pairs = defaultdict(dict)
    for row in rows:
        key = int(row["range_every_inserts"]), float(row["actual_late_pct"]), int(row["trial"])
        pairs[key][row["layout"]] = float(row["commands_per_second"])
    gains = defaultdict(list)
    for (every, late, _), rates in pairs.items():
        gains[every, late].append(100 * (rates["rotated"] / rates["packed"] - 1))
    return gains


def summarize(gains):
    rows = []
    for (every, late), values in sorted(gains.items()):
        low, _, high = quantiles(values, n=4, method="inclusive")
        rows.append(dict(every=every, late=late, median=median(values), low=low, high=high))
    return rows


def growth_sweep(rows):
    pairs = defaultdict(dict)
    for row in rows:
        key = int(row["range_every_inserts"]), float(row["actual_late_pct"]), int(row["trial"])
        pairs[key][row["layout"]] = row
    layouts = ("original", "batched")
    server = {layout: defaultdict(list) for layout in layouts}
    redis = {layout: defaultdict(list) for layout in layouts}
    for (every, late, _), rows_by_layout in pairs.items():
        packed = rows_by_layout["packed"]
        for layout in layouts:
            rotated = rows_by_layout[layout]
            server_gain = float(packed["server_us_per_write_with_reads"]) / float(rotated["server_us_per_write_with_reads"])
            redis_gain = float(rotated["commands_per_second"]) / float(packed["commands_per_second"])
            server[layout][every, late].append(100 * (server_gain - 1))
            redis[layout][every, late].append(100 * (redis_gain - 1))
    return dict(server={layout: summarize(server[layout]) for layout in layouts},
                redis={layout: summarize(redis[layout]) for layout in layouts},
                trials=len({row["trial"] for row in rows}), traces=len({row["seed"] for row in rows}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--growth", action="store_true", help="summarize the multi-chunk growth comparison")
    if parser.parse_args().growth:
        print(json.dumps(growth_sweep(read_rows("redis-growth-sweep-arm64-trials.csv"))))
    else:
        native = native_gains(read_rows("chunk-late-sweep-arm64-trials.csv"))
        redis = redis_gains(read_rows("redis-late-sweep-arm64-trials.csv"))
        print(json.dumps(dict(native=summarize(native), redis=summarize(redis))))
