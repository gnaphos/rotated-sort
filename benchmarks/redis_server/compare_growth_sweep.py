"""Sweep late-arrival rates across prefilled Redis Time Series chunks."""

import argparse
import csv
from pathlib import Path
import random
import sys

from compare_redis_server import benchmark_server, fixture, measure, verify


CAPACITY = 4096
PREFILL = 3 * CAPACITY
KEYS = tuple(f"growth:{i}" for i in range(4))
RATES = {
    0: (0, 1, 2, 3, 5, 7, 10, 15, 20, 30, 40, 50, 65, 80, 100),
    10: (0, 1, 3, 5, 10, 20, 30, 50, 75, 100),
    1: (0, 10, 25, 50, 75, 100),
}


def sweep(root, growth_module, trials):
    layouts = (("packed", "packed", None), ("original", "rotated", None),
               ("batched", "rotated", growth_module))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("trial", "seed", "requested_late_pct", "range_every_inserts", "layout", "actual_late_pct",
                     "commands_per_second", "add_server_us", "range_server_us", "add_p99_us", "range_p99_us",
                     "bytes_per_series", "server_us_per_write_with_reads", "chunks_per_series"))
    for trial in range(trials):
        seed = (91, 271, 991)[trial % 3]
        workloads = [
            (rate, every, fixture(CAPACITY, rate, every, exact=True, keys=KEYS, prefill=PREFILL,
                                  writes=CAPACITY, seed=seed))
            for every, rates in RATES.items() for rate in rates
        ]
        random.Random(trial).shuffle(workloads)
        for offset in range(len(layouts)):
            name, backend, module = layouts[(trial + offset) % len(layouts)]
            with benchmark_server(root, backend, module) as (client, _):
                verify(client)
                for rate, every, workload in workloads:
                    metrics = measure(client, CAPACITY, workload, keys=KEYS, multichunk=True)
                    writer.writerow((trial + 1, seed, rate, every, name, *metrics))
            sys.stdout.flush()
            print(f"completed trial {trial + 1} for {name}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path)
    parser.add_argument("--growth-module", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=6)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    sweep(args.build_root.resolve(), args.growth_module.resolve(), args.trials)
