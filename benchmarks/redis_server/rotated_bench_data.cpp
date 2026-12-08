#include "rotated_array.hpp"
#include "benchmark_chunk_stores.hpp"

#include <algorithm>
#include <bit>
#include <limits>
#include <memory>

#ifdef RLS_BENCH_DIAGNOSTICS
#include "benchmark_diagnostics.h"
#include <chrono>
#endif

namespace {
using Key = __uint128_t;
#if defined(RLS_BENCH_SLOTTED)
using Store = SlottedBenchStore<Key>;
#elif defined(RLS_BENCH_PACKED)
using Store = PackedBenchStore<Key>;
#else
using Store = rotated_sort::RotatedArray<Key>;
#endif
using Stamp = std::uint64_t;
using Size = std::size_t;
Size buffer_growths = 0;
Size chunk_splits = 0;

#ifdef RLS_BENCH_DIAGNOSTICS
using Clock = std::chrono::steady_clock;
RlsDiagnostics diagnostics{};

uint64_t elapsed_ns(Clock::time_point start, Clock::time_point end = Clock::now()) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
}

void observe_insert(Size size, Size reservation, Size depth, bool historical) {
    ++diagnostics.insert_count;
    diagnostics.historical_insert_count += historical;
    diagnostics.depth_sum += depth;
    diagnostics.occupancy_ppm_sum += size * uint64_t{1000000} / reservation;
    constexpr Size depth_bounds[] {1, 8, 32, 128, 512, 2048, 8192, 16384};
    static_assert(std::size(depth_bounds) + 1 == RLS_DEPTH_BINS);
    ++diagnostics.depth_hist[std::upper_bound(std::begin(depth_bounds), std::end(depth_bounds), depth)
                             - std::begin(depth_bounds)];
    ++diagnostics.occupancy_hist[size * 10 / reservation];
}
#endif

struct Sample {
    Stamp timestamp;
    double value;
};

static_assert(sizeof(Sample) == sizeof(Key));

Key encode(Stamp timestamp, double value = 0) {
    return (static_cast<Key>(timestamp) << 64) | std::bit_cast<Stamp>(value);
}

Sample decode(Key key) {
    return {static_cast<Stamp>(key >> 64), std::bit_cast<double>(static_cast<Stamp>(key))};
}

Size bytes_needed(Size count) {
#if defined(RLS_BENCH_SLOTTED)
    return count * (sizeof(Key) + sizeof(Store::Slot));
#elif defined(RLS_BENCH_PACKED)
    return count * sizeof(Key);
#else
    Size blocks = 0;
    while (blocks * (blocks + 3) / 2 < count) ++blocks;
    return count * sizeof(Key) + blocks * sizeof(Size);
#endif
}

Size reserve_within(Size bytes) {
    Size count = bytes / sizeof(Key);
    while (bytes_needed(count) > bytes) --count;
    return count;
}

struct Chunk {
    explicit Chunk(Size bytes)
        : bytes(bytes), capacity(reserve_within(bytes)), reserved_capacity(capacity), store(capacity) {}

    explicit Chunk(Store&& contents)
        : bytes(bytes_needed(contents.size())), capacity(contents.size()), reserved_capacity(capacity),
          store(std::move(contents)) {}

    void grow_for_backfill() {
        const Size next_capacity = capacity + 1;
        if (next_capacity > reserved_capacity) {
#if defined(RLS_BENCH_SINGLE_SAMPLE_GROWTH)
            const Size batch_size = 1;
#else
            const Size batch_size = std::clamp<Size>(capacity / 32, 1, 64);
#endif
            const Size next_reservation = capacity + batch_size;
#ifdef RLS_BENCH_DIAGNOSTICS
            const auto before = store.benchmark_buffers();
            const auto started = Clock::now();
#endif
            store.reserve(next_reservation);
#ifdef RLS_BENCH_DIAGNOSTICS
            diagnostics.growth_ns += elapsed_ns(started);
            const auto after = store.benchmark_buffers();
            for (Size i = 0; i < before.size(); ++i) {
                if (before[i].capacity != after[i].capacity) {
                    ++diagnostics.growth_vector_reallocs;
                    diagnostics.growth_copy_bytes += before[i].size * before[i].entry_bytes;
                }
            }
#endif
            reserved_capacity = next_reservation;
            ++buffer_growths;
        }
        // Redis checks this logical size to decide when to split the chunk.
        capacity = next_capacity;
        bytes = bytes_needed(capacity);
    }

    Size bytes;
    Size capacity;
    Size reserved_capacity;
    Store store;
};
}

extern "C" void* rls_new(Size bytes) {
#ifdef RLS_BENCH_DIAGNOSTICS
    const auto started = Clock::now();
    auto* chunk = new Chunk(bytes);
    diagnostics.new_chunk_ns += elapsed_ns(started);
    ++diagnostics.new_chunk_count;
    return chunk;
#else
    return new Chunk(bytes);
#endif
}
extern "C" void rls_free(void* raw) { delete static_cast<Chunk*>(raw); }

#ifdef RLS_BENCH_DIAGNOSTICS
extern "C" const RlsDiagnostics* rls_diagnostics() { return &diagnostics; }

extern "C" void rls_observe_range_scratch(uint64_t bytes, uint64_t ns) {
    ++diagnostics.range_scratch_grows;
    diagnostics.range_scratch_requested_bytes += bytes;
    diagnostics.range_scratch_ns += ns;
}
#endif

extern "C" void rls_replay_stats(Size* growths, Size* splits) {
    *growths = buffer_growths;
    *splits = chunk_splits;
}

extern "C" Size rls_count(const void* raw) { return static_cast<const Chunk*>(raw)->store.size(); }
extern "C" Size rls_bytes(const void* raw, bool include_struct) {
    const auto* chunk = static_cast<const Chunk*>(raw);
    return include_struct ? bytes_needed(chunk->reserved_capacity) + sizeof(Chunk) : chunk->bytes;
}

extern "C" Stamp rls_first(const void* raw) {
    const auto& store = static_cast<const Chunk*>(raw)->store;
    return store.empty() ? 0 : decode(store.select(0)).timestamp;
}

extern "C" Stamp rls_last(const void* raw) {
    const auto& store = static_cast<const Chunk*>(raw)->store;
    return store.empty() ? 0 : decode(store.select(store.size() - 1)).timestamp;
}

extern "C" double rls_last_value(const void* raw) {
    const auto& store = static_cast<const Chunk*>(raw)->store;
    return store.empty() ? 0 : decode(store.select(store.size() - 1)).value;
}

extern "C" bool rls_find(const void* raw, Stamp stamp, double* value) {
    const auto& store = static_cast<const Chunk*>(raw)->store;
    const auto rank = store.lower_bound_rank(encode(stamp));
    if (rank >= store.size()) return false;
    const Sample sample = decode(store.select(rank));
    if (sample.timestamp != stamp) return false;
    *value = sample.value;
    return true;
}

extern "C" bool rls_append(void* raw, Stamp stamp, double value) {
    auto& chunk = *static_cast<Chunk*>(raw);
    if (chunk.store.size() == chunk.capacity) return false;
#ifdef RLS_BENCH_DIAGNOSTICS
    observe_insert(chunk.store.size(), chunk.reserved_capacity, 0, false);
#endif
    chunk.store.insert(encode(stamp, value));
    return true;
}

extern "C" void rls_upsert(void* raw, Stamp stamp, double value, bool replace) {
    auto& chunk = *static_cast<Chunk*>(raw);
    if (replace) chunk.store.erase(chunk.store.lower_bound_rank(encode(stamp)));
#ifdef RLS_BENCH_DIAGNOSTICS
    const auto depth = chunk.store.size() - chunk.store.lower_bound_rank(encode(stamp));
    observe_insert(chunk.store.size(), chunk.reserved_capacity, depth, !replace);
#if defined(RLS_BENCH_PACKED)
    diagnostics.insert_record_bytes += depth * sizeof(Key);
#elif defined(RLS_BENCH_SLOTTED)
    diagnostics.insert_slot_bytes += depth * sizeof(Store::Slot);
#else
    const auto before = Store::benchmark_record_destinations;
#endif
#endif
    if (chunk.store.size() == chunk.capacity) chunk.grow_for_backfill();
    chunk.store.insert(encode(stamp, value));
#if defined(RLS_BENCH_DIAGNOSTICS) && !defined(RLS_BENCH_PACKED) && !defined(RLS_BENCH_SLOTTED)
    const auto destinations = Store::benchmark_record_destinations - before;
    // The historical insertion writes one new key. The other destinations relocate existing keys.
    if (destinations != 0) diagnostics.insert_record_bytes += (destinations - 1) * sizeof(Key);
#endif
}

extern "C" Size rls_range(const void* raw, Stamp start, Stamp end, Stamp* timestamps,
                          double* values, Size stride, bool reverse) {
    const auto& store = static_cast<const Chunk*>(raw)->store;
    if (store.empty() || start > end) return 0;
#ifdef RLS_BENCH_DIAGNOSTICS
    const auto lookup_start = Clock::now();
#endif
    const auto low = store.lower_bound_rank(encode(start));
    const auto high = end == std::numeric_limits<Stamp>::max() ? store.size() : store.lower_bound_rank(encode(end + 1));
#ifdef RLS_BENCH_DIAGNOSTICS
    const auto materialize_start = Clock::now();
    Size spans = 0;
#endif
    Size i = 0;
    store.for_each_sorted_span(low, high, [&](std::span<const Key> keys) {
#ifdef RLS_BENCH_DIAGNOSTICS
        spans += !keys.empty();
#endif
        for (Key key : keys) {
            const Size pos = reverse ? high - low - 1 - i : i;
            const Sample sample = decode(key);
            timestamps[pos] = sample.timestamp;
            values[pos * stride] = sample.value;
            ++i;
        }
    });
#ifdef RLS_BENCH_DIAGNOSTICS
    diagnostics.range_materialize_ns += elapsed_ns(materialize_start);
    diagnostics.range_lookup_ns += elapsed_ns(lookup_start, materialize_start);
    ++diagnostics.range_chunks;
    diagnostics.range_spans += spans;
    diagnostics.range_rows += high - low;
#endif
    return high - low;
}

extern "C" Size rls_delete_range(void* raw, Stamp start, Stamp end) {
    auto& chunk = *static_cast<Chunk*>(raw);
    if (start > end) return 0;
    const auto low = chunk.store.lower_bound_rank(encode(start));
    const auto high = end == std::numeric_limits<Stamp>::max() ? chunk.store.size() : chunk.store.lower_bound_rank(encode(end + 1));
    if (low == high) return 0;
    const auto ordered = chunk.store.normalize();
    std::vector<Key> kept(ordered.begin(), ordered.begin() + low);
    kept.insert(kept.end(), ordered.begin() + high, ordered.end());
    chunk.store = Store::from_sorted(kept, chunk.reserved_capacity);
    return high - low;
}

extern "C" void* rls_clone(const void* raw) {
    const auto& source = *static_cast<const Chunk*>(raw);
    auto result = std::make_unique<Chunk>(source.bytes);
    std::vector<Key> ordered;
    ordered.reserve(source.store.size());
    source.store.for_each_sorted_span(0, source.store.size(), [&](std::span<const Key> keys) {
        ordered.insert(ordered.end(), keys.begin(), keys.end());
    });
    result->store = Store::from_sorted(ordered, result->capacity);
    return result.release();
}

extern "C" void* rls_split(void* raw) {
    auto& head = *static_cast<Chunk*>(raw);
    const Size mid = (head.store.size() + 1) / 2;
#ifdef RLS_BENCH_DIAGNOSTICS
    const auto started = Clock::now();
#if !defined(RLS_BENCH_PACKED) && !defined(RLS_BENCH_SLOTTED)
    const auto before = Store::benchmark_record_destinations;
#endif
#endif
#if defined(RLS_BENCH_SLOTTED)
    const Size tail_size = head.store.size() - mid;
    auto tail = std::make_unique<Chunk>(head.store.copy_range(mid, head.store.size(), tail_size));
    auto head_store = head.store.copy_range(0, mid, mid);
#else
    const auto ordered = head.store.normalize();
    auto tail = std::make_unique<Chunk>(Store::from_sorted(ordered.subspan(mid), ordered.size() - mid));
    auto head_store = Store::from_sorted(ordered.first(mid), mid);
#endif
    head.store = std::move(head_store);
    head.capacity = mid;
    head.reserved_capacity = mid;
    head.bytes = bytes_needed(mid);
    ++chunk_splits;
#ifdef RLS_BENCH_DIAGNOSTICS
    diagnostics.split_ns += elapsed_ns(started);
    const Size samples = head.store.size() + tail->store.size();
    diagnostics.split_copy_bytes += samples * sizeof(Key);
#if defined(RLS_BENCH_SLOTTED)
    diagnostics.split_copy_bytes += samples * sizeof(Store::Slot);
#elif !defined(RLS_BENCH_PACKED)
    diagnostics.split_copy_bytes += (Store::benchmark_record_destinations - before) * sizeof(Key);
    diagnostics.split_copy_bytes += (head.store.benchmark_buffers()[1].size
                                  + tail->store.benchmark_buffers()[1].size) * sizeof(Size);
#endif
#endif
    return tail.release();
}
