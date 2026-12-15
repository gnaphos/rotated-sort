#include "benchmark_diagnostics.h"

#include <cstddef>
#include <cstdint>
#include <iostream>
#include <limits>
#include <memory>
#include <set>
#include <stdexcept>
#include <string_view>
#include <vector>

extern "C" {
void* rls_new(std::size_t bytes);
void rls_free(void* chunk);
bool rls_append(void* chunk, std::uint64_t timestamp, double value);
void rls_upsert(void* chunk, std::uint64_t timestamp, double value, bool replace);
std::size_t rls_count(const void* chunk);
void rls_replay_stats(std::size_t* growths, std::size_t* splits);
std::size_t rls_range(const void* chunk, std::uint64_t start, std::uint64_t end,
                      std::uint64_t* timestamps, double* values, std::size_t stride, bool reverse);
}

namespace {
using Size = std::size_t;
using Timestamp = std::uint64_t;

#if defined(RLS_BENCH_PACKED)
constexpr std::string_view layout = "packed";
#elif defined(RLS_BENCH_SLOTTED)
constexpr std::string_view layout = "slotted";
#else
constexpr std::string_view layout = "rotated";
#endif

Timestamp prefill_timestamp(Size rank) { return 2 * (rank + 1); }

void append(void* chunk, Timestamp timestamp, double value) {
    if (!rls_append(chunk, timestamp, value)) {
        throw std::logic_error("the fixture exceeds the reserved chunk capacity");
    }
}

void prefill(void* chunk, Size samples, bool staggered) {
    const Size stride = staggered ? 2 : 1;
    for (Size rank = 0; rank < samples; rank += stride) {
        append(chunk, prefill_timestamp(rank), static_cast<double>(rank));
    }
    if (staggered) {
        for (Size rank = 1; rank < samples; rank += 2) {
            rls_upsert(chunk, prefill_timestamp(rank), static_cast<double>(rank), false);
        }
    }
}

void verify_contents(const void* chunk, Size insert_rank, Size samples) {
    if (rls_count(chunk) != samples + 1) throw std::logic_error("incorrect number of samples");
    std::vector<Timestamp> timestamps(samples + 1);
    std::vector<double> values(samples + 1);
    const auto read = rls_range(chunk, 0, std::numeric_limits<Timestamp>::max(), timestamps.data(),
                                values.data(), 1, false);
    if (read != timestamps.size()) throw std::logic_error("incorrect number of returned samples");
    for (Size rank = 0; rank < read; ++rank) {
        const Size original_rank = rank - (rank > insert_rank);
        const auto expected_timestamp = rank == insert_rank ? 2 * insert_rank + 1
                                                            : prefill_timestamp(original_rank);
        const double expected_value = rank == insert_rank ? -1.0 : static_cast<double>(original_rank);
        if (timestamps[rank] != expected_timestamp || values[rank] != expected_value) {
            throw std::logic_error("timestamp or value differs from the sorted reference");
        }
    }
}

void measure(Size budget_kib, Size samples, Size depth, bool staggered) {
    const std::unique_ptr<void, decltype(&rls_free)> chunk(rls_new(budget_kib * 1024), rls_free);
    prefill(chunk.get(), samples, staggered);

    const Size rank = samples - depth;
    const Timestamp timestamp = 2 * rank + 1;
    Size growths_before, splits_before;
    rls_replay_stats(&growths_before, &splits_before);
    const RlsDiagnostics before = *rls_diagnostics();
    if (depth == 0) {
        append(chunk.get(), timestamp, -1.0);
    } else {
        rls_upsert(chunk.get(), timestamp, -1.0, false);
    }
    const RlsDiagnostics after = *rls_diagnostics();
    Size growths_after, splits_after;
    rls_replay_stats(&growths_after, &splits_after);

    const auto record_bytes = after.insert_record_bytes - before.insert_record_bytes;
    const auto slot_bytes = after.insert_slot_bytes - before.insert_slot_bytes;
    const auto growth_bytes = after.growth_copy_bytes - before.growth_copy_bytes;
    const auto split_bytes = after.split_copy_bytes - before.split_copy_bytes;
    if (after.insert_count - before.insert_count != 1 || after.depth_sum - before.depth_sum != depth
        || after.historical_insert_count - before.historical_insert_count != (depth != 0)
        || growths_after != growths_before || splits_after != splits_before
        || growth_bytes != 0 || split_bytes != 0) {
        throw std::logic_error("the counters do not describe a single insert into reserved space");
    }
    if ((depth == 0 && (record_bytes != 0 || slot_bytes != 0))
        || (layout == "packed" && (record_bytes != 16 * depth || slot_bytes != 0))
        || (layout == "slotted" && (record_bytes != 0 || slot_bytes != 2 * depth))) {
        throw std::logic_error("the append, packed, or slotted control failed");
    }
    verify_contents(chunk.get(), rank, samples);

    std::cout << budget_kib << ',' << samples << ',' << (staggered ? "staggered" : "sorted") << ','
              << depth << ',' << layout << ',' << record_bytes << ',' << slot_bytes << ','
              << growth_bytes << ',' << split_bytes << ',' << (record_bytes + slot_bytes) << '\n';
}

void sweep(Size budget_kib, Size samples) {
    std::set<Size> depths;
    for (Size depth = 0; depth <= samples; depth += samples / 256) depths.insert(depth);
    for (Size depth = 1; depth < samples; depth *= 2) depths.insert(depth);
    for (const bool staggered : {false, true}) {
        for (const Size depth : depths) measure(budget_kib, samples, depth, staggered);
    }
}
}

int main() {
    std::cout << "chunk_kib,prefill_samples,prefill_order,depth,layout,record_bytes,slot_bytes,"
                 "growth_copy_bytes,split_copy_bytes,insert_moved_bytes\n";
    sweep(64, 3072);
    sweep(256, 12288);
}
