#include "rotated_array.hpp"
#include "benchmark_chunk_stores.hpp"

#include <algorithm>
#include <bit>
#include <limits>
#include <memory>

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
            store.reserve(next_reservation);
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

extern "C" void* rls_new(Size bytes) { return new Chunk(bytes); }
extern "C" void rls_free(void* raw) { delete static_cast<Chunk*>(raw); }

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
    chunk.store.insert(encode(stamp, value));
    return true;
}

extern "C" void rls_upsert(void* raw, Stamp stamp, double value, bool replace) {
    auto& chunk = *static_cast<Chunk*>(raw);
    if (replace) chunk.store.erase(chunk.store.lower_bound_rank(encode(stamp)));
    if (chunk.store.size() == chunk.capacity) chunk.grow_for_backfill();
    chunk.store.insert(encode(stamp, value));
}

extern "C" Size rls_range(const void* raw, Stamp start, Stamp end, Stamp* timestamps,
                          double* values, Size stride, bool reverse) {
    const auto& store = static_cast<const Chunk*>(raw)->store;
    if (store.empty() || start > end) return 0;
    const auto low = store.lower_bound_rank(encode(start));
    const auto high = end == std::numeric_limits<Stamp>::max() ? store.size() : store.lower_bound_rank(encode(end + 1));
    Size i = 0;
    store.for_each_sorted_span(low, high, [&](std::span<const Key> keys) {
        for (Key key : keys) {
            const Size pos = reverse ? high - low - 1 - i : i;
            const Sample sample = decode(key);
            timestamps[pos] = sample.timestamp;
            values[pos * stride] = sample.value;
            ++i;
        }
    });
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
    return tail.release();
}
