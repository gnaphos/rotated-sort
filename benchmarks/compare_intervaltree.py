"""Replay IntervalTree's bundled allocation trace with two SortedList backends."""

import argparse
from importlib import import_module
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
from unittest.mock import patch

from rotated_sortedlist import SortedList as Rotated
from sortedcontainers import SortedList as Upstream
from sortedcontainers import __version__ as sortedcontainers_version
from sortedcontainers import sorteddict


def unsupported_reset(*args, **kwargs):
    raise AssertionError("this IntervalTree replay unexpectedly requested upstream load tuning")


def rotated_for_sorted_dict(*args, **kwargs):
    values = Rotated(*args, **kwargs)
    # SortedDict binds this private method when it constructs its key index.
    values._reset = unsupported_reset
    return values


def measure(replay, list_factory, list_type, expected):
    with patch.object(sorteddict, "SortedList", list_factory):
        start = perf_counter_ns()
        tree = replay.test_build_tree()
        elapsed = perf_counter_ns() - start

    if type(tree.boundary_table._list) is not list_type:
        raise AssertionError("IntervalTree used the wrong boundary index")
    if tree.items() != expected:
        raise AssertionError("IntervalTree did not reproduce the expected allocation state")
    return elapsed / 1_000_000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("intervaltree_checkout", type=Path)
    parser.add_argument("--trials", type=int, default=5)
    options = parser.parse_args()
    checkout = options.intervaltree_checkout.resolve()
    if options.trials < 1 or not (checkout / "test/issues/issue4.py").is_file():
        parser.error("use a positive trial count and a checkout with test/issues/issue4.py")

    sys.path.insert(0, str(checkout))
    replay = import_module("test.issues.issue4")
    from intervaltree import Interval

    expected = {Interval(*item) for item in replay.data.issue4_result.data}
    print(
        f"# Python {sys.version.split()[0]}, sortedcontainers {sortedcontainers_version}, "
        f"{len(replay.items)} events, {len(expected)} expected final intervals",
        flush=True,
    )
    print("trial,backend,milliseconds", flush=True)
    backends = (("upstream", Upstream, Upstream), ("rotated", rotated_for_sorted_dict, Rotated))
    timings = {name: [] for name, _, _ in backends}
    # Suppress the release test's progress output equally in both runs.
    with patch.object(replay, "ProgressBar", lambda total: lambda: None):
        for trial in range(options.trials):
            for offset in range(len(backends)):
                name, factory, typ = backends[(trial + offset) % len(backends)]
                elapsed = measure(replay, factory, typ, expected)
                timings[name].append(elapsed)
                print(f"{trial + 1},{name},{elapsed:.3f}", flush=True)
    for name, times in timings.items():
        print(f"median,{name},{median(times):.3f}", flush=True)


if __name__ == "__main__":
    main()
