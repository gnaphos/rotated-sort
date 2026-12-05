#include "../rotated_array.hpp"

#include <algorithm>
#include <bit>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <random>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {
using Key = std::int64_t;
using Size = std::size_t;
using Clock = std::chrono::steady_clock;
using RotatedArray = rotated_sort::RotatedArray<Key>;

class PlainChunk {
public:
    PlainChunk(std::span<const Key> ordered, Size capacity) {
        keys_.reserve(capacity);
        keys_.insert(keys_.end(), ordered.begin(), ordered.end());
    }

    Size size() const { return keys_.size(); }
    Key select(Size rank) const { return keys_.at(rank); }
    std::span<const Key> sorted() { return keys_; }

    void insert(Key key) {
        if (keys_.empty() || key >= keys_.back()) {
            keys_.push_back(key);
        } else {
            keys_.insert(std::upper_bound(keys_.begin(), keys_.end(), key), key);
        }
    }

    Key erase(Size rank) {
        const Key removed = keys_.at(rank);
        keys_.erase(keys_.begin() + static_cast<std::ptrdiff_t>(rank));
        return removed;
    }

private:
    std::vector<Key> keys_;
};

class RotatedChunk {
public:
    RotatedChunk(std::span<const Key> ordered, Size capacity)
        : keys_(RotatedArray::from_sorted(ordered, capacity)) {}

    Size size() const { return keys_.size(); }
    Key select(Size rank) const { return keys_.select(rank); }
    std::span<const Key> sorted() { return keys_.normalize(); }
    void insert(Key key) { keys_.insert(key); }
    Key erase(Size rank) { return keys_.erase(rank); }

private:
    RotatedArray keys_;
};

// Both leaf types run through exactly the same routing and rebalance code.
template<class Chunk>
class Chunked {
public:
    Chunked(std::span<const Key> ordered, Size capacity)
        : capacity_(capacity), size_(ordered.size()) {
        const Size load = capacity / 2;
        for (Size start = 0; start < size_; start += load) {
            auto part = ordered.subspan(start, std::min(load, size_ - start));
            chunks_.emplace_back(part, capacity_);
            maxima_.push_back(part.back());
        }
    }

    Size size() const { return size_; }

    void add(Key key) {
        if (chunks_.empty() || key >= maxima_.back()) {
            append(key);
        } else {
            const Size pos = std::upper_bound(maxima_.begin(), maxima_.end(), key) - maxima_.begin();
            auto& chunk = chunks_[pos];
            if (chunk.size() == capacity_) {
                const auto ordered = chunk.sorted();
                std::vector<Key> entries(ordered.begin(), ordered.end());
                entries.insert(std::upper_bound(entries.begin(), entries.end(), key), key);
                replace(pos, pos + 1, entries);
            } else {
                chunk.insert(key);
                change_count(pos, true);
            }
        }
        ++size_;
    }

    Key erase(Size rank) {
        const auto [pos, offset] = locate(rank);
        auto& chunk = chunks_[pos];
        const Size remaining = chunk.size() - 1;
        const bool tail = pos + 1 == chunks_.size();
        Key removed;
        if (tail && remaining == 0) {
            removed = chunk.select(0);
            chunks_.pop_back();
            maxima_.pop_back();
            if (counts_.size() > 1) counts_.pop_back();
        } else if (!tail && remaining < capacity_ / 4) {
            const auto ordered = chunk.sorted();
            const auto next = chunks_[pos + 1].sorted();
            std::vector<Key> entries(ordered.begin(), ordered.end());
            removed = entries[offset];
            entries.erase(entries.begin() + static_cast<std::ptrdiff_t>(offset));
            entries.insert(entries.end(), next.begin(), next.end());
            replace(pos, pos + 2, entries);
        } else {
            removed = chunk.erase(offset);
            if (offset == remaining) maxima_[pos] = chunk.select(remaining - 1);
            change_count(pos, false);
        }
        --size_;
        return removed;
    }

    Key select(Size rank) const {
        const auto [pos, offset] = locate(rank);
        return chunks_[pos].select(offset);
    }

    std::vector<Key> values() {
        std::vector<Key> result;
        result.reserve(size_);
        for (auto& chunk : chunks_) {
            const auto ordered = chunk.sorted();
            result.insert(result.end(), ordered.begin(), ordered.end());
        }
        return result;
    }

private:
    void append(Key key) {
        if (!chunks_.empty() && chunks_.back().size() < capacity_) {
            chunks_.back().insert(key);
            maxima_.back() = key;
            return;
        }
        if (!chunks_.empty() && !counts_.empty()) {
            const Size pos = counts_.size();
            counts_.push_back(chunks_.back().size() + prefix(pos - 1) - prefix(pos - low_bit(pos)));
        }
        chunks_.emplace_back(std::span<const Key>(&key, 1), capacity_);
        maxima_.push_back(key);
    }

    void replace(Size start, Size end, std::span<const Key> ordered) {
        chunks_.erase(chunks_.begin() + start, chunks_.begin() + end);
        maxima_.erase(maxima_.begin() + start, maxima_.begin() + end);
        if (ordered.size() > capacity_) {
            insert_chunk(start, ordered.first(ordered.size() / 2));
            insert_chunk(start + 1, ordered.subspan(ordered.size() / 2));
        } else {
            insert_chunk(start, ordered);
        }
        counts_.clear();
    }

    void insert_chunk(Size pos, std::span<const Key> ordered) {
        chunks_.emplace(chunks_.begin() + pos, ordered, capacity_);
        maxima_.insert(maxima_.begin() + pos, ordered.back());
    }

    static Size low_bit(Size pos) { return pos & (0 - pos); }

    Size prefix(Size pos) const {
        Size result = 0;
        for (; pos; pos -= low_bit(pos)) result += counts_[pos];
        return result;
    }

    void change_count(Size chunk, bool growing) {
        for (Size pos = chunk + 1; pos < counts_.size(); pos += low_bit(pos)) {
            if (growing) ++counts_[pos];
            else --counts_[pos];
        }
    }

    void build_counts() const {
        // A Fenwick tree over lengths of all chunks except the tail.
        counts_.resize(chunks_.size());
        for (Size pos = 1; pos < counts_.size(); ++pos) {
            counts_[pos] += chunks_[pos - 1].size();
            const Size parent = pos + low_bit(pos);
            if (parent < counts_.size()) counts_[parent] += counts_[pos];
        }
    }

    std::pair<Size, Size> locate(Size rank) const {
        if (rank >= size_) throw std::out_of_range("rank outside chunked list");
        const Size tail_start = size_ - chunks_.back().size();
        if (rank >= tail_start) return {chunks_.size() - 1, rank - tail_start};
        if (counts_.empty()) build_counts();
        Size pos = 0;
        for (Size step = std::bit_floor(counts_.size() - 1); step; step >>= 1) {
            const Size candidate = pos + step;
            if (candidate < counts_.size() && counts_[candidate] <= rank) {
                pos = candidate;
                rank -= counts_[pos];
            }
        }
        return {pos, rank};
    }

    Size capacity_;
    Size size_;
    std::vector<Chunk> chunks_;
    std::vector<Key> maxima_;
    mutable std::vector<Size> counts_;
};

void require(bool check) {
    if (!check) throw std::runtime_error("comparison returned different contents or rank results");
}

void verify() {
    std::mt19937_64 rng(71);
    for (const Size capacity : {8, 32, 128, 512}) {
        std::vector<Key> expected;
        Chunked<PlainChunk> plain({}, capacity);
        Chunked<RotatedChunk> rotated({}, capacity);
        auto add = [&](Key key) {
            expected.insert(std::upper_bound(expected.begin(), expected.end(), key), key);
            plain.add(key);
            rotated.add(key);
        };
        auto erase = [&](Size pos) {
            require(plain.erase(pos) == expected[pos]);
            require(rotated.erase(pos) == expected[pos]);
            expected.erase(expected.begin() + pos);
        };
        for (Size i = 0; i < 3 * capacity; ++i) {
            add(static_cast<Key>(i));
            require(rotated.select(i / 2) == expected[i / 2]);
        }
        for (Size i = 0; i < 20'000; ++i) {
            if (expected.empty() || rng() % 9 < 5) {
                add(static_cast<Key>(rng() % (4 * capacity)) - static_cast<Key>(2 * capacity));
            } else {
                erase(rng() % expected.size());
            }
            if (!expected.empty()) {
                const Size rank = rng() % expected.size();
                require(plain.select(rank) == expected[rank]);
                require(rotated.select(rank) == expected[rank]);
            }
            if (i % 127 == 0) {
                for (Size rank = 0; rank < expected.size(); ++rank) {
                    require(rotated.select(rank) == expected[rank]);
                }
            }
        }
        require(plain.values() == expected);
        require(rotated.values() == expected);
        while (!expected.empty()) erase(expected.size() - 1);
        add(-10);
        require(rotated.select(0) == -10);
    }
}

struct Sample {
    double ms;
    Key checksum;
    std::vector<Key> values;
};

template<class Chunk, class Exercise>
Sample measure(std::span<const Key> initial, Size capacity, const Exercise& exercise) {
    Chunked<Chunk> collection(initial, capacity);
    const auto start = Clock::now();
    const Key checksum = exercise(collection);
    const auto elapsed = std::chrono::duration<double, std::milli>(Clock::now() - start);
    return {elapsed.count(), checksum, collection.values()};
}

double median(std::vector<double> times) {
    std::sort(times.begin(), times.end());
    const Size mid = times.size() / 2;
    return times.size() % 2 ? times[mid] : (times[mid - 1] + times[mid]) / 2;
}

template<class Exercise>
void compare(Size size, Size capacity, Size trials, std::string_view name,
             std::span<const Key> initial, const Exercise& exercise) {
    std::vector<double> plain_times, rotated_times;
    for (Size trial = 0; trial < trials; ++trial) {
        Sample plain, rotated;
        if (trial % 2 == 0) {
            plain = measure<PlainChunk>(initial, capacity, exercise);
            rotated = measure<RotatedChunk>(initial, capacity, exercise);
        } else {
            rotated = measure<RotatedChunk>(initial, capacity, exercise);
            plain = measure<PlainChunk>(initial, capacity, exercise);
        }
        require(plain.checksum == rotated.checksum && plain.values == rotated.values);
        plain_times.push_back(plain.ms);
        rotated_times.push_back(rotated.ms);
    }
    std::cout << size << ',' << capacity << ',' << name << ',' << median(plain_times)
              << ',' << median(rotated_times) << std::endl;
}

void run(Size size, Size trials) {
    std::mt19937_64 rng(982140);
    std::vector<Key> ordered;
    std::vector<Size> build_ranks, ranks;
    for (Size i = 0; i < size; ++i) {
        ordered.push_back(static_cast<Key>(i * 16));
        build_ranks.push_back(rng() % (i + 1));
        ranks.push_back(rng() % size);
    }
    auto shuffled = ordered;
    std::shuffle(shuffled.begin(), shuffled.end(), rng);
    const Size delay = std::min<Size>(32'768, size / 2);
    std::vector<Key> late;
    late.reserve(size);
    for (Size i = 0; i < size; ++i) {
        if (i % 100) late.push_back(ordered[i]);
        if (i >= delay && (i - delay) % 100 == 0) late.push_back(ordered[i - delay]);
    }
    for (Size pending = (size - delay + 99) / 100 * 100; pending < size; pending += 100) {
        late.push_back(ordered[pending]);
    }
    require(late.size() == size);
    std::vector<Key> churn_keys;
    for (Size i = 0; i < size / 10; ++i) churn_keys.push_back(static_cast<Key>(rng() % (size * 16)));

    for (const Size capacity : {128, 512, 2048, 8192}) {
        compare(size, capacity, trials, "shuffled_add", {}, [&](auto& data) {
            for (Key key : shuffled) data.add(key);
            return Key{0};
        });
        compare(size, capacity, trials, "late_add_read", {}, [&](auto& data) {
            Key checksum = 0;
            for (Size i = 0; i < size; ++i) {
                data.add(late[i]);
                checksum ^= data.select(build_ranks[i]);
            }
            return checksum;
        });
        compare(size, capacity, trials, "random_read", ordered, [&](auto& data) {
            Key checksum = 0;
            for (Size rank : ranks) checksum ^= data.select(rank);
            return checksum;
        });
        compare(size, capacity, trials, "random_churn", ordered, [&](auto& data) {
            Key checksum = 0;
            for (Size i = 0; i < churn_keys.size(); ++i) {
                checksum ^= data.erase(ranks[i]);
                data.add(churn_keys[i]);
                checksum ^= data.select(ranks[size - 1 - i]);
            }
            return checksum;
        });
        compare(size, capacity, trials, "front_churn", ordered, [&](auto& data) {
            Key checksum = 0;
            for (Size i = 0; i < churn_keys.size(); ++i) {
                checksum ^= data.erase(0);
                data.add(-static_cast<Key>(i + 1));
            }
            return checksum;
        });
    }
}
}

int main(int argc, char** argv) {
    try {
        verify();
        if (argc == 2 && std::string_view(argv[1]) == "--verify") {
            std::cout << "Native checks passed\n";
            return 0;
        }
        const Size size = argc > 1 ? std::stoull(argv[1]) : 100'000;
        const Size trials = argc > 2 ? std::stoull(argv[2]) : 7;
        if (argc > 3 || size < 10 || trials == 0) throw std::invalid_argument("usage: compare_native [size>=10] [trials>=1]");
        std::cout << "# medians of " << trials << " trials in milliseconds\n";
        std::cout << "size,capacity,workload,plain_ms,rotated_ms\n";
        run(size, trials);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
