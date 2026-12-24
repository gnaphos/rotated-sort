# Two-level Rotated Sort

This repository accompanies [*Mutable Chunk Layouts for Time-Series Backfill: An Experimental Study*](paper/rotated-backfill.pdf). It includes the C++ implementation, the Python SortedList-compatible library, and the [Redis Time Series benchmarks and trial data](benchmarks/redis_server/README.md).

The [paper source and build instructions](paper/README.md) include the write-cost and Citi Bike range diagnostics. The [Linux replay guide](benchmarks/redis_server/linux/README.md) includes the build scripts, pinned inputs and measured results.

`rotated_array.hpp` is a header-only C++20 implementation of **two-level Rotated Insertion Sort**. It keeps keys in one contiguous array and stores one rotation offset per block. It supports signed and unsigned integer keys, including duplicates, and orders them in ascending order.

Copy the header into your project and include it. A C++20 standard library is the only dependency. From this directory, build the example with `c++ -std=c++20 -O3 example.cpp -o example` and run `./example`.

## Online insertion and rank queries

```cpp
#include "rotated_array.hpp"

rotated_sort::RotatedArray<int> keys;
keys.reserve(100);                    // Optional when you know the eventual size.
keys.insert(7);
keys.insert(-2);
keys.insert(7);

int smallest = keys.select(0);         // -2
auto rank = keys.lower_bound_rank(7);  // 1
auto match = keys.find(7);             // A matching sorted rank, 1 or 2.
bool present = keys.contains(7);       // true
auto sorted = keys.normalize();        // A span over {-2, 7, 7}.
```

`select` uses zero-based ranks and throws `std::out_of_range` for a rank outside the current array. `lower_bound_rank` counts the keys strictly smaller than its argument, including when the argument is absent. `find` returns any matching sorted rank or `std::nullopt`. It can return immediately when a separator matches. With duplicates, use `lower_bound_rank` to get the first possible position. `contains` uses the same direct search as `find`.

`normalize` makes the backing array physically sorted and returns a read-only view. Consume that view before the next mutation or destruction of the array. Insertion and rank queries can continue after normalization. The container also provides `size`, `empty`, and `clear`.

`erase(rank)` removes and returns a key by zero-based sorted rank. `RotatedArray<Key>::from_sorted(keys)` builds the layout directly from an already sorted span.

## In-place batch sorting

```cpp
#include "rotated_array.hpp"
#include <array>

std::array data{9, -3, 4, 4, 1};
rotated_sort::RotatedArray<int>::sort(data);
// data contains {-3, 1, 4, 4, 9}.
```

`sort` accepts a writable `std::span<Key>`, which can refer to a vector, an array, or a subrange. It allocates the rotation offsets before moving any keys and sorts directly in the caller's buffer.

## Costs

| Operation | Cost |
| --- | --- |
| `insert` | O(√n) worst-case work with enough reserved capacity. A key-buffer reallocation can take O(n). |
| `erase` | O(√n) worst-case work. |
| `select` | O(1) on a fixed-width machine with constant-time square root. The computed block index is checked against integer block boundaries. |
| `lower_bound_rank`, `find`, `contains` | O(log n) worst case. `find` and `contains` can reject a key outside the stored range in O(1). |
| `normalize` | O(n) |
| Batch `sort` | O(n^(3/2)) worst-case time and O(√n) auxiliary machine words. |

The online container grows automatically if inserts exceed its reserved capacity. Reserving the expected key count up front avoids reallocations during insertion. The shared layout implements the ungapped two-level design from [Rotated Library Sort (CATS 2013)](https://cgi.cse.unsw.edu.au/~wong/papers/cats13.pdf).

## Python SortedList API

Install the package on Python 3.10 or later with `python -m pip install .` from the repository root. It uses the Python standard library and can coexist with `sortedcontainers`.

```python
from rotated_sortedlist import SortedList

events = SortedList(key=lambda event: event["timestamp"])
events.add({"timestamp": 30, "id": "c"})
events.add({"timestamp": 10, "id": "a"})
events.add({"timestamp": 20, "id": "b"})

second_event = events[1]        # The original object with timestamp 20.
late_window = events[:2]       # A regular list in sorted order.
removed = events.pop(0)        # Remove by sorted position.
```

`SortedList`, `SortedKeyList`, and the historical `SortedListWithKey` alias implement the documented public collection operations from `sortedcontainers` 2.4.0. This includes keyed ordering, arbitrary comparable objects, duplicate values, lookup by position, slicing, rank queries, range iteration, sequence comparisons, insertion, and deletion. Upstream's private internals and load-factor tuning are specific to its own storage layout. Import and pickle module paths are `rotated_sortedlist`.

The Python package retains object references and optionally caches a key per entry. It groups entries into chunks of at most 128 items. Each chunk uses the same separator-and-rotation layout as the C++ example. Inserts and deletes carry entries only within the affected chunk. Away from the end of the list, full chunks split and sparse chunks merge or redistribute with their neighbor. The last chunk can grow until it reaches capacity, then append opens a new chunk.

Chunk maxima locate a chunk by key. A Fenwick tree of chunk lengths locates it by global rank, then the rotated layout resolves the local rank directly. With `b` chunks, routing by rank or key takes `O(log b)` time once the rank index has been built. An ordinary mutation only moves entries within a bounded chunk. Splits and merges can take `O(b)` time to change the outer lists, and the next lookup that needs the rank index can also take `O(b)` to rebuild it.

Run the test suite from this directory with `PYTHONPATH=python python -m unittest discover -s tests -v`. To enable the differential checks, install `sortedcontainers==2.4.0` into the test environment.

With `sortedcontainers==2.4.0` installed, run `PYTHONPATH=python python benchmarks/compare_chunked.py` to time the public API on keyed records. The benchmark includes upstream and an ordinary-list control using the same chunk boundaries and rank index. To include the previous single-array implementation, make that version importable as `original_rotated_sortedlist` and pass `--with-original`.

## Matched native chunk benchmark

From this directory, build and run the C++ benchmark with:

```sh
c++ -std=c++20 -O3 -DNDEBUG benchmarks/compare_native_chunks.cpp -o /tmp/compare-native-chunks
/tmp/compare-native-chunks 100000 9
```

Both versions store signed 64-bit keys and share the chunk routing, split, merge, and rank index. The benchmark verifies inserts, deletes, and rank queries against a sorted reference before timing. It reports medians in milliseconds for each workload and capacity. The optional `--verify` argument runs the correctness checks alone.

## IntervalTree application benchmark

With `sortedcontainers==2.4.0` available, point the runner at an IntervalTree 3.2.1 source checkout.

```sh
PYTHONPATH=python python benchmarks/compare_intervaltree.py /path/to/intervaltree-3.2.1
```

The runner executes IntervalTree's allocation and free replay against both backends. It swaps the sorted list constructor used by `SortedDict` within the benchmark process, verifies the active backend, and checks the final interval set against the release fixture.

## Fixed-size directory leaf benchmark

Build and run from this directory.

```sh
c++ -std=c++20 -O3 -DNDEBUG benchmarks/compare_directory_leaf.cpp -o /tmp/compare-directory-leaf
/tmp/compare-directory-leaf 131072 9
```

The benchmark measures one in-memory leaf with a 64 KiB storage budget. It compares a packed array, an XFS-style nearest-gap scan, the same gap policy with a bitmap, and the native rotated array. Each entry holds a 32-bit hash and a 32-bit address. The budget includes a common 64-byte header and the bitmap or pivot metadata when applicable.

All layouts replay the same synthetic deletes, inserts, and lookups. The runner verifies each lookup and the final leaf contents. Use `--verify` for the correctness checks alone. The results measure leaf operations in userspace. Kernel traversal, journaling, and disk I/O are outside the timing. [XFS leaf gap policy](https://github.com/torvalds/linux/blob/v6.12/fs/xfs/libxfs/xfs_dir2_leaf.c#L507-L619) · [XFS leaf insertion](https://github.com/torvalds/linux/blob/v6.12/fs/xfs/libxfs/xfs_dir2_node.c#L497-L540)

## Redis Time Series benchmark

The [Redis benchmark](benchmarks/redis_server/README.md) compares three uncompressed chunk layouts on `TS.ADD` and `TS.RANGE`. It includes the server runner, source changes, and timing data. The separate C++ chunk benchmark measures the same kind of operations without Redis command overhead.
