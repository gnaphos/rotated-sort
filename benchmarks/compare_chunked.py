"""Compare SortedList layouts end to end on keyed Python records."""

import argparse
from array import array
from operator import itemgetter
from random import Random
from statistics import median
from sys import version
from time import perf_counter_ns

from rotated_sortedlist import SortedKeyList as Rotated
from rotated_sortedlist._chunked_layout import _ChunkedLayout
from sortedcontainers import SortedKeyList as Upstream


class _PlainChunk(list):
    insert_at = list.insert
    erase_at = list.pop


class _PlainLayout(_ChunkedLayout):
    _chunk_type = _PlainChunk


class PlainChunks(Rotated):
    _layout_type = _PlainLayout


def late_arrivals(records):
    delay = min(32_768, len(records) // 2)
    for index, record in enumerate(records):
        if index % 100:
            yield record
        pending = index - delay
        if pending >= 0 and pending % 100 == 0:
            yield records[pending]
    first_pending = (len(records) - delay + 99) // 100 * 100
    yield from records[first_pending::100]


def add_all(data, arrivals):
    add = data.add
    for record in arrivals:
        add(record)
    return 0


def add_and_read(data, arrivals, ranks):
    add = data.add
    checksum = 0
    for record, rank in zip(arrivals, ranks):
        add(record)
        checksum ^= data[rank][1]
    return checksum


def read_all(data, ranks):
    checksum = 0
    for rank in ranks:
        checksum ^= data[rank][1]
    return checksum


def pop_all(data, ranks):
    pop = data.pop
    checksum = 0
    for rank in ranks:
        checksum ^= pop(rank)[1]
    return checksum


def churn(data, arrivals, removals, reads):
    add, pop = data.add, data.pop
    checksum = 0
    for record, remove_rank, read_rank in zip(arrivals, removals, reads):
        checksum ^= pop(remove_rank)[1]
        add(record)
        checksum ^= data[read_rank][1]
    return checksum


def workloads(size):
    rng = Random(982140)
    records = [(index * 16, index) for index in range(size)]
    during_build = array("I", (rng.randrange(index + 1) for index in range(size)))
    reads = array("I", (rng.randrange(size) for _ in range(size)))
    count = max(1, size // 10)
    removals = array("I", (rng.randrange(size - index) for index in range(count)))
    shuffled = list(records)
    rng.shuffle(shuffled)
    delayed = list(late_arrivals(records))
    mixed_additions = [(rng.randrange(16 * size), size + index) for index in range(count)]
    mixed_removals = array("I", (rng.randrange(size) for _ in range(count)))

    return {
        "ascending_add": ((), add_all, (records,)),
        "late_add": ((), add_all, (delayed,)),
        "shuffled_add": ((), add_all, (shuffled,)),
        "late_add_and_read": ((), add_and_read, (delayed, during_build)),
        "random_read": (records, read_all, (reads,)),
        "random_pop": (records, pop_all, (removals,)),
        "mixed_pop_add_read": (records, churn, (mixed_additions, mixed_removals, reads)),
    }


def compare(factories, setup, exercise, args, trials):
    timings = [[] for _ in factories]
    expected = None
    key = itemgetter(0)
    for trial in range(trials):
        # Rotate order to distribute warm-up and machine-load effects.
        for offset in range(len(factories)):
            index = (trial + offset) % len(factories)
            data = factories[index][1](setup, key=key)
            start = perf_counter_ns()
            checksum = exercise(data, *args)
            elapsed = perf_counter_ns() - start
            actual = (list(data), checksum)
            if expected is None:
                expected = actual
            if actual != expected:
                raise AssertionError(f"{factories[index][0]} returned different results")
            timings[index].append(elapsed / 1_000_000)
    return [f"{median(samples):.3f}" for samples in timings]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=100_000)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--scenario", action="append", help="run only this workload (repeatable)")
    parser.add_argument("--with-original", action="store_true",
                        help="also import the pre-chunking package as original_rotated_sortedlist")
    options = parser.parse_args()
    if options.size < 2 or options.trials < 1:
        parser.error("use a size of at least 2 and at least one trial")

    factories = [("upstream", Upstream), ("plain_chunks", PlainChunks), ("rotated_chunks", Rotated)]
    if options.with_original:
        from original_rotated_sortedlist import SortedKeyList as Original

        factories.append(("original_rotated", Original))

    fixtures = workloads(options.size)
    names = options.scenario or list(fixtures)
    for name in names:
        if name not in fixtures:
            parser.error(f"unknown scenario {name!r}, choose from {', '.join(fixtures)}")
    print(f"# Python {version.split()[0]}, size={options.size}, "
          f"median of {options.trials}, chunk capacity={_ChunkedLayout._capacity}, milliseconds", flush=True)
    print(",".join(["workload", *(name for name, _ in factories)]), flush=True)
    for name in names:
        setup, exercise, args = fixtures[name]
        print(",".join([name, *compare(factories, setup, exercise, args, options.trials)]), flush=True)


if __name__ == "__main__":
    main()
