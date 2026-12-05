#include "../rotated_array.hpp"

#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <numeric>
#include <random>
#include <string>
#include <unordered_set>

namespace {
using Key = __uint128_t;
using Stamp = std::uint64_t;
using Size = std::size_t;
using Clock = std::chrono::steady_clock;
using RotatedArray = rotated_sort::RotatedArray<Key>;

Stamp timestamp(Key key) { return static_cast<Stamp>(key >> 64); }
Key sample(Stamp time, double value = 0) {
    return (static_cast<Key>(time) << 64) | std::bit_cast<Stamp>(value);
}

std::uint64_t digest(std::span<const Key> samples) {
    std::uint64_t sum = samples.size();
    for (Key value : samples) sum += timestamp(value) ^ static_cast<std::uint64_t>(value);
    return sum;
}

Size rotated_slots(Size slots) {
    const Size budget = slots * sizeof(Key);
    for (;; --slots) {
        Size blocks = 0;
        while (blocks * (blocks + 3) / 2 < slots) ++blocks;
        if (slots * sizeof(Key) + blocks * sizeof(Size) <= budget) return slots;
    }
}

template<bool linear>
class PackedChunk {
public:
    PackedChunk(std::span<const Key> initial, Size capacity) {
        data_.reserve(capacity);
        data_.assign(initial.begin(), initial.end());
    }

    void insert(Key value) {
        if (value > data_.back()) {
            data_.push_back(value);
        } else {
            data_.insert(lower_bound(value), value);
        }
    }

    Size range(Stamp from, Stamp to, std::span<Key> out) const {
        const auto begin = lower_bound(sample(from));
        const auto end = linear
            ? std::find_if(begin, data_.end(), [to](Key key) { return timestamp(key) > to; })
            : std::lower_bound(begin, data_.end(), sample(to + 1));
        std::copy(begin, end, out.begin());
        return end - begin;
    }

    std::vector<Key> values() const { return data_; }

private:
    std::vector<Key>::const_iterator lower_bound(Key value) const {
        if constexpr (linear) {
            return std::find_if(data_.begin(), data_.end(), [value](Key key) { return key >= value; });
        } else {
            return std::lower_bound(data_.begin(), data_.end(), value);
        }
    }

    std::vector<Key> data_;
};

class RotatedChunk {
public:
    RotatedChunk(std::span<const Key> initial, Size capacity)
        : data_(RotatedArray::from_sorted(initial, rotated_slots(capacity))) {}

    void insert(Key value) { data_.insert(value); }

    Size range(Stamp from, Stamp to, std::span<Key> out) const {
        const Size begin = data_.lower_bound_rank(sample(from));
        const Size end = data_.lower_bound_rank(sample(to + 1));
        auto target = out.begin();
        data_.for_each_sorted_span(begin, end, [&](std::span<const Key> span) {
            target = std::copy(span.begin(), span.end(), target);
        });
        return end - begin;
    }

    std::vector<Key> values() {
        const auto ordered = data_.normalize();
        return {ordered.begin(), ordered.end()};
    }

private:
    RotatedArray data_;
};

class SlottedChunk {
    using Slot = std::uint16_t;

public:
    static Size slots_for(Size capacity) {
        return capacity * sizeof(Key) / (sizeof(Key) + sizeof(Slot));
    }

    SlottedChunk(std::span<const Key> initial, Size capacity) {
        const Size slots = slots_for(capacity);
        if (slots > std::numeric_limits<Slot>::max() || initial.size() > slots) {
            throw std::invalid_argument("slotted chunk exceeds its slot budget");
        }
        records_.reserve(slots);
        order_.reserve(slots);
        records_.assign(initial.begin(), initial.end());
        order_.resize(initial.size());
        std::iota(order_.begin(), order_.end(), Slot{0});
    }

    void insert(Key value) {
        const auto position = order_.empty() || records_[order_.back()] < value ? order_.end() : lower_bound(value);
        const auto slot = static_cast<Slot>(records_.size());
        records_.push_back(value);
        order_.insert(position, slot);
    }

    Size range(Stamp from, Stamp to, std::span<Key> out) const {
        const auto begin = lower_bound(sample(from));
        const auto end = lower_bound(sample(to + 1));
        std::transform(begin, end, out.begin(), [this](Slot slot) { return records_[slot]; });
        return end - begin;
    }

    std::vector<Key> values() const {
        std::vector<Key> ordered;
        ordered.reserve(order_.size());
        for (Slot slot : order_) ordered.push_back(records_[slot]);
        return ordered;
    }

private:
    std::vector<Slot>::const_iterator lower_bound(Key value) const {
        return std::lower_bound(order_.begin(), order_.end(), value,
                                [this](Slot slot, Key key) { return records_[slot] < key; });
    }

    std::vector<Key> records_;
    std::vector<Slot> order_;
};

struct Step {
    Key inserted;
    Stamp from;
    Stamp to;
    bool query;
};

struct Fixture {
    std::vector<Key> initial;
    std::vector<Step> steps;
    std::vector<Key> expected;
    Size late_count = 0;
};

Fixture make_fixture(Size capacity, Size late_percent, Size query_every, Size range_width, bool exact = false,
                     Size maximum_slots = 0) {
    std::mt19937_64 rng(91);
    Fixture fixture;
    std::unordered_set<Stamp> used;
    constexpr Stamp spacing = 65536;
    Stamp tail = 0;
    for (Size i = 0; i < capacity / 2; ++i) {
        tail += spacing;
        fixture.initial.push_back(sample(tail, i * 0.25));
        used.insert(tail);
    }
    fixture.expected = fixture.initial;
    const Size step_count = (maximum_slots == 0 ? capacity : maximum_slots) * 95 / 100 - fixture.initial.size();
    std::vector<bool> late_steps(step_count);
    if (exact) {
        std::fill_n(late_steps.begin(), (step_count * late_percent + 50) / 100, true);
        std::mt19937_64 order(931);
        std::shuffle(late_steps.begin(), late_steps.end(), order);
    }
    for (Size step = 0; step < step_count; ++step) {
        const Size i = fixture.initial.size() + step;
        Stamp time;
        if (exact ? late_steps[step] : rng() % 100 < late_percent) {
            do time = 1 + rng() % (tail - 1); while (used.contains(time));
            ++fixture.late_count;
        } else {
            tail += spacing;
            time = tail;
        }
        used.insert(time);
        const Key value = sample(time, i * 0.25);
        const bool query = query_every != 0 && i % query_every == 0;
        fixture.steps.push_back({value, 0, 0, query});
        fixture.expected.push_back(value);
    }
    // Use a separate stream for queries to preserve the insert sequence.
    for (Step& step : fixture.steps) {
        if (step.query) {
            step.from = rng() % tail;
            step.to = step.from + range_width * spacing;
        }
    }
    std::sort(fixture.expected.begin(), fixture.expected.end());
    return fixture;
}

template<class Chunk>
void verify_ranges(Size maximum_slots = 0) {
    const Size capacity = 4096;
    const auto fixture = make_fixture(capacity, 80, 1, 128, false, maximum_slots);
    PackedChunk<false> plain(fixture.initial, capacity);
    Chunk candidate(fixture.initial, capacity);
    std::vector<Key> lhs(capacity), rhs(capacity);
    for (const auto& step : fixture.steps) {
        plain.insert(step.inserted);
        candidate.insert(step.inserted);
        const Size n = plain.range(step.from, step.to, lhs);
        const Size k = candidate.range(step.from, step.to, rhs);
        if (n != k || !std::equal(lhs.begin(), lhs.begin() + n, rhs.begin())) {
            throw std::runtime_error("range differs from packed control");
        }
    }
    if (candidate.values() != fixture.expected) throw std::runtime_error("wrong final values");
}

struct Timing {
    double ns_per_insert;
    std::uint64_t checksum;
};

template<class Chunk>
Timing measure(const Fixture& fixture, Size capacity) {
    const Size repeats = (131072 + fixture.steps.size() - 1) / fixture.steps.size();
    std::vector<Key> output(capacity);
    std::chrono::nanoseconds elapsed{0};
    std::uint64_t checksum = 0;
    for (Size repeat = 0; repeat < repeats; ++repeat) {
        Chunk chunk(fixture.initial, capacity);
        const auto start = Clock::now();
        for (const Step& step : fixture.steps) {
            chunk.insert(step.inserted);
            if (step.query) {
                const Size count = chunk.range(step.from, step.to, output);
                checksum += digest(std::span<const Key>(output).first(count));
            }
        }
        elapsed += Clock::now() - start;
        if (chunk.values() != fixture.expected) throw std::runtime_error("wrong inserted values");
    }
    return {elapsed.count() / static_cast<double>(repeats * fixture.steps.size()), checksum};
}

constexpr Size trials = 7;

template<Size count>
auto benchmark_trials(const Fixture& fixture, Size capacity,
                      const std::array<Timing (*)(const Fixture&, Size), count>& backends) {
    std::array<std::array<double, trials>, count> samples;
    for (Size trial = 0; trial < trials; ++trial) {
        std::array<Timing, count> results;
        for (Size offset = 0; offset < backends.size(); ++offset) {
            const Size backend = (trial + offset) % backends.size();
            results[backend] = backends[backend](fixture, capacity);
            samples[backend][trial] = results[backend].ns_per_insert;
        }
        for (const auto& result : results) {
            if (result.checksum != results.front().checksum) throw std::runtime_error("range checksums differ");
        }
    }
    return samples;
}

void compare(Size capacity, Size late, Size every, Size width, bool sweep = false) {
    const auto fixture = make_fixture(capacity, late, every, width, sweep);
    constexpr auto backends = std::array{measure<PackedChunk<true>>, measure<PackedChunk<false>>, measure<RotatedChunk>};
    auto samples = benchmark_trials(fixture, capacity, backends);
    if (sweep) {
        const double actual_late = 100.0 * fixture.late_count / fixture.steps.size();
        for (Size trial = 0; trial < trials; ++trial) {
            std::cout << trial + 1 << ',' << capacity * sizeof(Key) / 1024 << ',' << late << ','
                      << actual_late << ',' << every << ',' << width;
            for (const auto& times : samples) std::cout << ',' << times[trial];
            std::cout << '\n';
        }
        return;
    }
    std::cout << capacity * sizeof(Key) / 1024 << ',' << late << ',' << every << ',' << width;
    for (auto& times : samples) {
        std::sort(times.begin(), times.end());
        std::cout << ',' << times[trials / 2];
    }
    std::cout << std::endl;
}

void compare_slotted(Size capacity, Size late, Size every, Size width) {
    const auto fixture = make_fixture(capacity, late, every, width, true, SlottedChunk::slots_for(capacity));
    constexpr auto backends = std::array{measure<PackedChunk<false>>, measure<SlottedChunk>, measure<RotatedChunk>};
    const auto samples = benchmark_trials(fixture, capacity, backends);
    const double actual_late = 100.0 * fixture.late_count / fixture.steps.size();
    for (Size trial = 0; trial < trials; ++trial) {
        std::cout << trial + 1 << ',' << capacity * sizeof(Key) / 1024 << ',' << late << ','
                  << actual_late << ',' << every << ',' << width;
        for (const auto& times : samples) std::cout << ',' << times[trial];
        std::cout << '\n';
    }
}
}

int main(int argc, char** argv) {
    try {
        verify_ranges<RotatedChunk>();
        verify_ranges<SlottedChunk>(SlottedChunk::slots_for(4096));
        if (argc == 2 && std::string(argv[1]) == "--verify") {
            std::cout << "Sorted ranges match the packed reference\n";
            return 0;
        }
        if (argc == 2 && std::string(argv[1]) == "--sweep") {
            std::cout << "trial,chunk_kib,requested_late_pct,actual_late_pct,range_every_inserts,target_range_width,"
                      << "linear_packed_ns,binary_packed_ns,rotated_ns\n";
            for (Size late : {0, 1, 2, 3, 5, 7, 10, 15, 20, 25, 30, 40, 50, 60, 75, 100}) {
                compare(4096, late, 0, 0, true);
                compare(4096, late, 10, 32, true);
                compare(4096, late, 1, 128, true);
            }
            return 0;
        }
        if (argc == 2 && std::string(argv[1]) == "--slotted") {
            std::cout << "trial,chunk_kib,requested_late_pct,actual_late_pct,range_every_inserts,target_range_width,"
                      << "binary_packed_ns,slotted_ns,rotated_ns\n";
            for (Size capacity : {256, 4096, 16384}) {
                for (Size late : {0, 1, 5, 10, 20, 40, 60, 80, 100}) {
                    compare_slotted(capacity, late, 0, 0);
                    compare_slotted(capacity, late, 10, 32);
                    compare_slotted(capacity, late, 1, 128);
                }
            }
            return 0;
        }
        std::cout << "# Chunk-level C++ benchmark, medians of seven runs, ns per insert including scheduled queries\n"
                  << "chunk_kib,late_percent,query_every_inserts,target_range_width,linear_packed_ns,binary_packed_ns,rotated_ns\n";
        for (Size capacity : {256, 4096, 16384}) {
            for (Size late : {1, 10, 50}) {
                compare(capacity, late, 0, 0);
                compare(capacity, late, 10, 32);
                compare(capacity, late, 1, 128);
            }
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
