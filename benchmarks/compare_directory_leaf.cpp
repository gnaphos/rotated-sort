#include "../rotated_array.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <random>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {
using Key = std::uint64_t;
using Size = std::size_t;
using Clock = std::chrono::steady_clock;
using RotatedArray = rotated_sort::RotatedArray<Key>;

constexpr Size page_bytes = 64 * 1024;
constexpr Size header_bytes = 64;
constexpr Size packed_capacity = (page_bytes - header_bytes) / sizeof(Key);
constexpr Size word_bits = std::numeric_limits<Key>::digits;
constexpr Size gap_words = (packed_capacity + word_bits - 1) / word_bits;
constexpr Size bitmap_capacity = packed_capacity - gap_words;

constexpr Size pivot_count(Size records) {
    Size block = 0;
    for (; block * (block + 3) / 2 < records; ++block) {}
    return block;
}

constexpr Size rotated_capacity = [] {
    Size records = packed_capacity;
    while (header_bytes + records * sizeof(Key) + pivot_count(records) * sizeof(Size) > page_bytes) {
        --records;
    }
    return records;
}();

std::uint32_t hash_of(Key entry) { return static_cast<std::uint32_t>(entry >> 32); }
bool live(Key entry) { return static_cast<std::uint32_t>(entry) != 0; }

Key record(std::uint32_t address) {
    // A permutation of 32-bit values supplies uniformly dispersed hashes.
    std::uint32_t hash = address;
    hash ^= hash >> 16;
    hash *= 0x7feb352dU;
    hash ^= hash >> 15;
    hash *= 0x846ca68bU;
    hash ^= hash >> 16;
    return (static_cast<Key>(hash) << 32) | address;
}

void require(bool condition, std::string_view message) {
    if (!condition) throw std::runtime_error(std::string(message));
}

class PackedLeaf {
public:
    explicit PackedLeaf(std::span<const Key> ordered) {
        entries_.reserve(packed_capacity);
        entries_.assign(ordered.begin(), ordered.end());
    }

    void add(Key key) {
        require(entries_.size() < packed_capacity, "packed leaf is full");
        entries_.insert(std::lower_bound(entries_.begin(), entries_.end(), key), key);
    }

    bool erase(Key key) {
        auto it = std::lower_bound(entries_.begin(), entries_.end(), key);
        if (it == entries_.end() || *it != key) return false;
        entries_.erase(it);
        return true;
    }

    bool contains(Key key) const { return std::binary_search(entries_.begin(), entries_.end(), key); }
    std::vector<Key> values() const { return entries_; }

private:
    std::vector<Key> entries_;
};

class RotatedLeaf {
public:
    explicit RotatedLeaf(std::span<const Key> ordered)
        : entries_(RotatedArray::from_sorted(ordered, rotated_capacity)) {}

    void add(Key key) {
        require(entries_.size() < rotated_capacity, "rotated leaf is full");
        entries_.insert(key);
    }

    bool erase(Key key) {
        const auto rank = entries_.find(key);
        if (!rank) return false;
        entries_.erase(*rank);
        return true;
    }

    bool contains(Key key) const { return entries_.contains(key); }

    std::vector<Key> values() {
        const auto ordered = entries_.normalize();
        return {ordered.begin(), ordered.end()};
    }

private:
    RotatedArray entries_;
};

// Userspace model of the XFS v6.12 directory leaf's stale-slot policy.
// The optional bitmap replaces the search for stale slots.
template<bool index_gaps>
class GapLeaf {
public:
    explicit GapLeaf(std::span<const Key> ordered, Size capacity = index_gaps ? bitmap_capacity : packed_capacity)
        : capacity_(capacity) {
        entries_.reserve(capacity_);
        entries_.assign(ordered.begin(), ordered.end());
    }

    void add(Key key) {
        Size index = lower_hash(key);
        if (stale_ == 0) {
            require(entries_.size() < capacity_, "gap leaf is full");
            entries_.insert(entries_.begin() + index, key);
            return;
        }

        Size gap = nearest_gap(index);
        if (entries_.size() == capacity_ && stale_ > 1) {
            compact_except(index, gap);
        }
        auto* slots = entries_.data();
        if (gap < index) {
            std::memmove(slots + gap, slots + gap + 1, (index - gap - 1) * sizeof(Key));
            slots[index - 1] = key;
        } else {
            std::memmove(slots + index + 1, slots + index, (gap - index) * sizeof(Key));
            slots[index] = key;
        }
        if constexpr (index_gaps) gaps_[gap / word_bits] &= ~gap_bit(gap);
        --stale_;
    }

    bool erase(Key key) {
        const Size pos = find(key);
        if (pos == entries_.size()) return false;
        entries_[pos] = static_cast<Key>(hash_of(key)) << 32;
        if constexpr (index_gaps) gaps_[pos / word_bits] |= gap_bit(pos);
        ++stale_;
        return true;
    }

    bool contains(Key key) const { return find(key) != entries_.size(); }
    std::span<const Key> physical_slots() const { return entries_; }

    std::vector<Key> values() const {
        std::vector<Key> result;
        for (Key entry : entries_) {
            if (live(entry)) result.push_back(entry);
        }
        std::sort(result.begin(), result.end());
        return result;
    }

private:
    Size lower_hash(Key key) const {
        const auto by_hash = [](Key a, Key b) { return hash_of(a) < hash_of(b); };
        return std::lower_bound(entries_.begin(), entries_.end(), key, by_hash) - entries_.begin();
    }

    Size find(Key key) const {
        for (Size pos = lower_hash(key); pos < entries_.size() && hash_of(entries_[pos]) == hash_of(key); ++pos) {
            if (entries_[pos] == key) return pos;
        }
        return entries_.size();
    }

    Size nearest_gap(Size index) const {
        if constexpr (index_gaps) return nearest_indexed_gap(index);

        Size left = index;
        while (left && live(entries_[left - 1])) --left;

        Size right = index;
        while (right < entries_.size() && live(entries_[right])) {
            if (left && right - index > index - left) return left - 1;
            ++right;
        }
        if (left && (right == entries_.size() || index - left < right - index)) return left - 1;
        return right;
    }

    static Key gap_bit(Size index) { return Key{1} << (index % word_bits); }

    Size nearest_indexed_gap(Size index) const {
        Size left = 0;
        if (index) {
            Size word = (index - 1) / word_bits;
            Key bits = gaps_[word] & (~Key{0} >> (word_bits - 1 - (index - 1) % word_bits));
            while (!bits && word) bits = gaps_[--word];
            if (bits) left = (word + 1) * word_bits - std::countl_zero(bits);
        }

        Size right = entries_.size();
        if (index < entries_.size()) {
            Size word = index / word_bits;
            Key bits = gaps_[word] & (~Key{0} << (index % word_bits));
            const Size last_word = (entries_.size() - 1) / word_bits;
            while (!bits && word < last_word) {
                if (left && (word + 1) * word_bits - index > index - left) return left - 1;
                bits = gaps_[++word];
            }
            if (bits) right = word * word_bits + std::countr_zero(bits);
        }
        if (left && (right == entries_.size() || index - left < right - index)) return left - 1;
        return right;
    }

    void compact_except(Size& index, Size& gap) {
        Size write = 0;
        Size new_index = 0;
        Size new_gap = 0;
        for (Size read = 0; read < entries_.size(); ++read) {
            if (read == gap) new_gap = write;
            else if (!live(entries_[read])) continue;
            if (read < index) ++new_index;
            if (read != write) entries_[write] = entries_[read];
            ++write;
        }
        entries_.resize(write);
        index = new_index;
        gap = new_gap;
        stale_ = 1;
        if constexpr (index_gaps) {
            gaps_.fill(0);
            gaps_[gap / word_bits] = gap_bit(gap);
        }
    }

    Size capacity_;
    Size stale_ = 0;
    std::vector<Key> entries_;
    [[no_unique_address]] std::array<Key, index_gaps ? gap_words : 0> gaps_{};
};

enum class Kind { add, erase, hit, miss };

struct Operation {
    Key key;
    Kind kind;
};

struct Trace {
    std::vector<Key> initial;
    std::vector<Operation> operations;
    std::vector<Key> final;
};

Trace make_trace(Size live_count, Size replacements, Size burst, Size lookups_per_replacement) {
    Trace trace;
    std::mt19937_64 random(982140);
    std::uint32_t next_address = 1;
    std::vector<Key> active, removed;
    active.reserve(live_count);
    removed.reserve(burst);
    for (Size i = 0; i < live_count; ++i) active.push_back(record(next_address++));
    trace.initial = active;
    std::sort(trace.initial.begin(), trace.initial.end());

    trace.operations.reserve(replacements * (2 + lookups_per_replacement));
    for (Size offset = 0; offset < replacements; offset += burst) {
        const Size count = std::min(burst, replacements - offset);
        removed.clear();
        for (Size i = 0; i < count; ++i) {
            const Size slot = random() % active.size();
            removed.push_back(active[slot]);
            trace.operations.push_back({active[slot], Kind::erase});
            active[slot] = active.back();
            active.pop_back();
        }
        for (Size i = 0; i < count; ++i) {
            const Key value = record(next_address++);
            active.push_back(value);
            trace.operations.push_back({value, Kind::add});
        }
        for (Size i = 0; i < lookups_per_replacement * count; ++i) {
            if (i % 4 == 0) {
                trace.operations.push_back({removed[random() % removed.size()], Kind::miss});
            } else {
                trace.operations.push_back({active[random() % active.size()], Kind::hit});
            }
        }
    }
    trace.final = std::move(active);
    std::sort(trace.final.begin(), trace.final.end());
    return trace;
}

template<class Leaf>
double measure(const Trace& trace) {
    Leaf leaf(trace.initial);
    const auto start = Clock::now();
    for (const auto [key, kind] : trace.operations) {
        switch (kind) {
            case Kind::add: leaf.add(key); break;
            case Kind::erase: require(leaf.erase(key), "failed to remove live entry"); break;
            case Kind::hit: require(leaf.contains(key), "missed live entry"); break;
            case Kind::miss: require(!leaf.contains(key), "found deleted entry"); break;
        }
    }
    const auto elapsed = std::chrono::duration<double, std::milli>(Clock::now() - start);
    require(leaf.values() == trace.final, "wrong final leaf contents");
    return elapsed.count();
}

template<bool index_gaps>
void verify_compaction() {
    // Force a full leaf to compact multiple stale slots, with hash collisions.
    const Key h = Key{11} << 32;
    const std::array<Key, 4> ordered{h + 1, h + 2, h + 3, h + 4};
    GapLeaf<index_gaps> full(ordered, ordered.size());
    require(full.erase(h + 2) && full.erase(h + 4), "could not mark slots stale");
    require(!full.contains(h + 2) && full.contains(h + 3), "bad collision lookup");
    full.add(h + 5);
    full.add(h + 6);
    require(full.values() == std::vector<Key>{h + 1, h + 3, h + 5, h + 6}, "bad full-leaf compaction");
}

void verify() {
    verify_compaction<false>();
    verify_compaction<true>();
    const auto full_trace = make_trace(128, 2'000, 17, 0);
    GapLeaf<false> scanning(full_trace.initial, 128);
    GapLeaf<true> indexed(full_trace.initial, 128);
    for (const auto [key, kind] : full_trace.operations) {
        if (kind == Kind::erase) {
            require(scanning.erase(key) && indexed.erase(key), "bad full-leaf deletion");
        } else {
            scanning.add(key);
            indexed.add(key);
        }
        require(std::ranges::equal(scanning.physical_slots(), indexed.physical_slots()), "bitmap changed gap selection");
    }
    require(indexed.values() == full_trace.final, "bad full-leaf replay");

    for (Size burst : {1, 8, 64}) {
        const auto trace = make_trace(300, 2'000, burst, 4);
        measure<PackedLeaf>(trace);
        measure<GapLeaf<false>>(trace);
        measure<GapLeaf<true>>(trace);
        measure<RotatedLeaf>(trace);
    }
}

double median(std::vector<double>& samples) {
    std::sort(samples.begin(), samples.end());
    const Size mid = samples.size() / 2;
    return samples.size() % 2 ? samples[mid] : (samples[mid - 1] + samples[mid]) / 2;
}

void compare(Size live_count, Size replacements, Size burst, Size lookups, Size trials) {
    const auto trace = make_trace(live_count, replacements, burst, lookups);
    const std::array runners{measure<PackedLeaf>, measure<GapLeaf<false>>, measure<GapLeaf<true>>, measure<RotatedLeaf>};
    std::array<std::vector<double>, runners.size()> samples;
    for (Size trial = 0; trial < trials; ++trial) {
        for (Size offset = 0; offset < runners.size(); ++offset) {
            const Size index = (trial + offset) % runners.size();
            samples[index].push_back(runners[index](trace));
        }
    }
    std::cout << live_count << ',' << burst << ',' << lookups << ',' << trace.operations.size();
    for (auto& times : samples) std::cout << ',' << median(times);
    std::cout << std::endl;
}
}

int main(int argc, char** argv) {
    try {
        verify();
        if (argc == 2 && std::string_view(argv[1]) == "--verify") {
            std::cout << "Directory leaf checks passed\n";
            return 0;
        }
        const Size replacements = argc > 1 ? std::stoull(argv[1]) : 131'072;
        const Size trials = argc > 2 ? std::stoull(argv[2]) : 7;
        if (argc > 3 || !replacements || !trials ||
            replacements > std::numeric_limits<std::uint32_t>::max() - packed_capacity - 1) {
            throw std::invalid_argument("usage: compare_directory_leaf [replacements] [trials]");
        }
        std::cout << "# " << page_bytes << " bytes per leaf, packed/gap capacity " << packed_capacity
                  << ", bitmap gap capacity " << bitmap_capacity
                  << ", rotated capacity " << rotated_capacity << ", " << replacements
                  << " replacements, medians of " << trials << " trials in milliseconds\n";
        std::cout << "live_entries,burst,lookups_per_replacement,operations,packed_ms,gap_scan_ms,gap_bitmap_ms,rotated_ms\n";
        for (Size live_count : {6'000, 7'900}) {
            compare(live_count, replacements, 1, 0, trials);
            compare(live_count, replacements, 64, 0, trials);
            compare(live_count, replacements, 1, 8, trials);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
