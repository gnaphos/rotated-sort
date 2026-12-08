#pragma once

#include <algorithm>
#include <cmath>
#include <concepts>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <optional>
#include <span>
#include <stdexcept>
#include <type_traits>
#include <utility>
#include <vector>

#ifdef RLS_BENCH_DIAGNOSTICS
#include <array>
#endif

namespace rotated_sort {

#ifdef RLS_BENCH_DIAGNOSTICS
namespace detail {
struct BenchmarkBuffer {
    std::size_t size;
    std::size_t capacity;
    std::size_t entry_bytes;
};
using BenchmarkBuffers = std::array<BenchmarkBuffer, 2>;
}
#endif

template<std::integral Key = std::uint64_t>
    requires std::same_as<Key, std::remove_cv_t<Key>> && (!std::same_as<Key, bool>)
class RotatedArray {
public:
    using value_type = Key;
    using size_type = std::size_t;

    RotatedArray() = default;

    explicit RotatedArray(size_type capacity) { reserve(capacity); }

    RotatedArray(const RotatedArray&) = default;

    RotatedArray(RotatedArray&& other) noexcept
        : keys_(std::move(other.keys_)), layout_(std::move(other.layout_)) {
        other.clear();
    }

    RotatedArray& operator=(RotatedArray other) noexcept {
        keys_.swap(other.keys_);
        layout_.pivots.swap(other.layout_.pivots);
        return *this;
    }

    [[nodiscard]] size_type size() const noexcept { return keys_.size(); }
    [[nodiscard]] bool empty() const noexcept { return keys_.empty(); }

#ifdef RLS_BENCH_DIAGNOSTICS
    static inline size_type benchmark_record_destinations = 0;

    [[nodiscard]] detail::BenchmarkBuffers benchmark_buffers() const noexcept {
        return {{{keys_.size(), keys_.capacity(), sizeof(Key)},
                 {layout_.pivots.size(), layout_.pivots.capacity(), sizeof(size_type)}}};
    }
#endif

    void reserve(size_type capacity) {
        keys_.reserve(capacity);
        layout_.reserve(capacity);
    }

    void clear() noexcept {
        keys_.clear();
        layout_.pivots.clear();
    }

    void insert(Key key) {
        keys_.push_back(key);
        try {
            layout_.insert(keys_, key);
        } catch (...) {
            // A pivot allocation can fail before the layout modifies any keys.
            keys_.pop_back();
            throw;
        }
    }

    // Build from keys already sorted in ascending order.
    [[nodiscard]] static RotatedArray from_sorted(std::span<const Key> keys, size_type capacity = 0) {
        RotatedArray result(std::max(keys.size(), capacity));
        result.keys_.insert(result.keys_.end(), keys.begin(), keys.end());
        for (size_type block = 0; Layout::start(block) < keys.size(); ++block) {
            const size_type length = std::min(block + 1, keys.size() - Layout::start(block) - 1);
            result.layout_.pivots.push_back(length == 0 ? 0 : length - 1);
        }
        return result;
    }

    // Remove and return the key at the zero-based sorted rank.
    Key erase(size_type rank) {
        if (rank >= size()) throw std::out_of_range("RotatedArray rank out of range");
        const Key removed = layout_.erase(keys_, rank);
        keys_.pop_back();
        return removed;
    }

    // Returns the key at the zero-based sorted rank.
    [[nodiscard]] Key select(size_type rank) const {
        if (rank >= size()) throw std::out_of_range("RotatedArray rank out of range");
        return layout_.select(keys_, rank);
    }

    // Visit [first, last) in sorted order using contiguous views into the array.
    // The visitor must not modify the array or retain a view across mutations.
    template<class Visitor>
    void for_each_sorted_span(size_type first, size_type last, Visitor&& visit) const {
        if (first > last || last > size()) throw std::out_of_range("RotatedArray range out of bounds");
        if (first < last) layout_.for_each_sorted_span(keys_, first, last, visit);
    }

    // Returns the number of keys strictly less than key.
    [[nodiscard]] size_type lower_bound_rank(Key key) const noexcept {
        return layout_.lower_bound_rank(keys_, key);
    }

    // Returns the sorted rank of any matching key, or std::nullopt if absent.
    [[nodiscard]] std::optional<size_type> find(Key key) const noexcept {
        return layout_.find(keys_, key);
    }

    [[nodiscard]] bool contains(Key key) const noexcept {
        return find(key).has_value();
    }

    // Returns a view of the sorted backing array. Use it until the next mutation.
    [[nodiscard]] std::span<const Key> normalize() & noexcept {
        layout_.normalize(keys_);
        return keys_;
    }

    // Sorts the caller's array in place, with auxiliary storage for rotation offsets.
    static void sort(std::span<Key> keys) {
        if (keys.size() > static_cast<size_type>(std::numeric_limits<std::ptrdiff_t>::max())) {
            throw std::length_error("RotatedArray span is too large");
        }
        Layout layout;
        layout.reserve(keys.size());
        for (size_type i = 0; i < keys.size(); ++i) {
            layout.insert(keys.first(i + 1), keys[i]);
        }
        layout.normalize(keys);
    }

private:
    struct Layout {
        // The pivot is the last position in the logical order of each rotated list.
        std::vector<size_type> pivots;

        // Zero-based block b holds one separator followed by up to b + 1 keys.
        static constexpr size_type start(size_type block) noexcept {
            return block % 2 == 0 ? (block / 2) * (block + 3) : block * ((block + 3) / 2);
        }

        static size_type block_for(size_type rank) noexcept {
            const double discriminant = 8.0 * static_cast<double>(rank) + 9.0;
            auto block = static_cast<size_type>((std::sqrt(discriminant) - 3.0) * 0.5);
            while (start(block) > rank) --block;
            while (start(block + 1) <= rank) ++block;
            return block;
        }

        static constexpr size_type wrap(size_type index, size_type length) noexcept {
            return index < length ? index : index - length;
        }

        static constexpr size_type previous(size_type index, size_type length) noexcept {
            return index == 0 ? length - 1 : index - 1;
        }

        template<class Access>
        static size_type lower_bound(size_type begin, size_type end, Key key, Access at) noexcept {
            while (begin < end) {
                const size_type middle = begin + (end - begin) / 2;
                if (at(middle) < key) {
                    begin = middle + 1;
                } else {
                    end = middle;
                }
            }
            return begin;
        }

        template<class Access>
        static std::pair<size_type, bool> find_or_lower_bound(size_type end, Key key,
                                                             Access at) noexcept {
            size_type begin = 0;
            while (begin < end) {
                const size_type middle = begin + (end - begin) / 2;
                const Key candidate = at(middle);
                if (candidate == key) return {middle, true};
                if (candidate < key) {
                    begin = middle + 1;
                } else {
                    end = middle;
                }
            }
            return {begin, false};
        }

        template<class Access>
        static size_type tail_lower_bound(size_type length, Key key, Access at) noexcept {
            size_type end = length;
            for (size_type distance = 1; distance <= length; distance *= 2) {
                const size_type probe = length - distance;
                if (at(probe) < key) return lower_bound(probe + 1, end, key, at);
                end = probe;
                if (distance > length / 2) break;
            }
            return lower_bound(0, end, key, at);
        }

        static size_type lower_bound_in_list(std::span<const Key> list, size_type minimum,
                                             Key key) noexcept {
            return lower_bound(0, list.size(), key, [&](size_type rank) {
                return list[wrap(minimum + rank, list.size())];
            });
        }

        void reserve(size_type capacity) {
            if (capacity) pivots.reserve(block_for(capacity - 1) + 1);
        }

        static void count_record_destinations([[maybe_unused]] size_type count) noexcept {
#ifdef RLS_BENCH_DIAGNOSTICS
            benchmark_record_destinations += count;
#endif
        }

        // Keeps the smallest keys in the full list and returns the greatest key.
        Key exchange(std::span<Key> list, size_type& pivot, Key key) noexcept {
            const size_type length = list.size();
            const Key maximum = list[pivot];
            if (key >= maximum) return key;

            const size_type minimum = wrap(pivot + 1, length);
            if (key <= list[minimum]) {
                list[pivot] = key;
                count_record_destinations(1);
                pivot = previous(pivot, length);
                return maximum;
            }

            const size_type rank = lower_bound_in_list(list, minimum, key);
            const size_type target = wrap(minimum + rank, length);
            Key* const data = list.data();
            if (target < pivot) {
                std::memmove(data + target + 1, data + target, (pivot - target) * sizeof(Key));
                count_record_destinations(pivot - target);
            } else if (target > pivot) {
                // The shifted interval crosses the end of the underlying array.
                std::memmove(data + 1, data, pivot * sizeof(Key));
                data[0] = data[length - 1];
                count_record_destinations(pivot + length - target);
                if (target + 1 < length) {
                    std::memmove(data + target + 1, data + target, (length - target - 1) * sizeof(Key));
                }
            }
            data[target] = key;
            count_record_destinations(1);
            return maximum;
        }

        void insert(std::span<Key> keys, Key key) {
            const size_type used = keys.size() - 1;
            const size_type blocks = pivots.size();
            const bool opens_block = used == start(blocks);
            if (opens_block) pivots.push_back(0);

            // The final, growing list is physically sorted until it becomes a full block.
            if (used == 0 || key >= keys[used - 1]) {
                keys[used] = key;
                if (!opens_block) pivots.back() = used - start(blocks - 1) - 1;
                return;
            }

            const size_type successor = tail_lower_bound(blocks, key, [&](size_type block) {
                return keys[start(block)];
            });
            const size_type first = successor == 0 ? 0 : successor - 1;
            const size_type last = blocks - 1;
            if (key < keys[start(first)]) {
                key = std::exchange(keys[start(first)], key);
                count_record_destinations(1);
            }

            if (first < last) {
                key = exchange(keys.subspan(start(first) + 1, first + 1), pivots[first], key);
                for (size_type block = first + 1; block < last; ++block) {
                    // The incoming key becomes the separator. The old separator
                    // becomes the list's minimum, in the slot vacated by its maximum.
                    const size_type separator = start(block);
                    key = std::exchange(keys[separator], key);
                    size_type& pivot = pivots[block];
                    key = std::exchange(keys[separator + 1 + pivot], key);
                    count_record_destinations(2);
                    pivot = previous(pivot, block + 1);
                }
                key = std::exchange(keys[start(last)], key);
                count_record_destinations(1);
            }

            const size_type offset = start(last) + 1;
            if (opens_block) {
                keys[used] = exchange(keys.subspan(offset, last + 1), pivots[last], key);
                count_record_destinations(1);
            } else {
                const size_type position = first < last ? offset : offset + tail_lower_bound(
                    used - offset, key, [&](size_type rank) { return keys[offset + rank]; });
                if (position < used) {
                    Key* const target = keys.data() + position;
                    std::memmove(target + 1, target, (used - position) * sizeof(Key));
                }
                keys[position] = key;
                count_record_destinations(used - position + 1);
                pivots[last] = used - offset;
            }
        }

        void fill_gap(std::span<Key> keys, size_type block, size_type offset, Key incoming) noexcept {
            const size_type base = start(block);
            auto list = keys.subspan(base + 1, block + 1);
            size_type& pivot = pivots[block];
            const size_type minimum = wrap(pivot + 1, list.size());
            if (offset == 0) {
                keys[base] = list[minimum];
                offset = 1;
            }
            if (offset == 1) {
                list[minimum] = incoming;
                pivot = minimum;
                return;
            }

            const size_type target = wrap(pivot + offset, list.size());
            auto* data = list.data();
            if (target < pivot) {
                std::memmove(data + target, data + target + 1, (pivot - target) * sizeof(Key));
            } else if (target > pivot) {
                std::memmove(data + target, data + target + 1, (list.size() - target - 1) * sizeof(Key));
                data[list.size() - 1] = data[0];
                std::memmove(data, data + 1, pivot * sizeof(Key));
            }
            list[pivot] = incoming;
        }

        Key erase(std::span<Key> keys, size_type rank) noexcept {
            const Key removed = select(keys, rank);
            const size_type first = block_for(rank);
            const size_type last = pivots.size() - 1;
            const size_type separator = start(last);
            for (size_type block = first; block < last; ++block) {
                const size_type offset = block == first ? rank - start(block) : 0;
                fill_gap(keys, block, offset, keys[start(block + 1)]);
            }

            const size_type target = first == last ? rank : separator;
            const size_type new_size = keys.size() - 1;
            if (target < new_size) {
                std::memmove(keys.data() + target, keys.data() + target + 1, (new_size - target) * sizeof(Key));
            }
            if (new_size == separator) {
                pivots.pop_back();
                if (!pivots.empty()) {
                    // The preceding block becomes the physically sorted tail.
                    auto list = keys.subspan(start(last - 1) + 1, last);
                    std::rotate(list.begin(), list.begin() + pivots.back() + 1, list.end());
                    pivots.back() = last - 1;
                }
            } else {
                pivots.back() = new_size > separator + 1 ? new_size - separator - 2 : 0;
            }
            return removed;
        }

        [[nodiscard]] Key select(std::span<const Key> keys, size_type rank) const noexcept {
            const size_type block = block_for(rank);
            const size_type separator = start(block);
            if (rank == separator) return keys[separator];

            const size_type offset = separator + 1;
            const size_type length = std::min(block + 1, keys.size() - offset);
            return keys[offset + wrap(pivots[block] + (rank - separator), length)];
        }

        template<class Visitor>
        void for_each_sorted_span(std::span<const Key> keys, size_type first, size_type last,
                                  Visitor& visit) const {
            for (size_type block = block_for(first); first < last; ++block) {
                const size_type base = start(block);
                const size_type block_end = std::min(keys.size(), start(block + 1));
                const size_type end = std::min(last, block_end);
                const size_type length = block_end - base - 1;
                const size_type pivot = pivots[block];
                if (length == 0 || pivot == length - 1) {
                    visit(keys.subspan(first, end - first));
                } else {
                    if (first == base) {
                        visit(keys.subspan(base, 1));
                        ++first;
                    }
                    if (first < end) {
                        const size_type physical = wrap(pivot + (first - base), length);
                        const size_type count = std::min(end - first, length - physical);
                        visit(keys.subspan(base + 1 + physical, count));
                        if (count < end - first) visit(keys.subspan(base + 1, end - first - count));
                    }
                }
                first = end;
            }
        }

        [[nodiscard]] size_type lower_bound_rank(std::span<const Key> keys, Key key) const noexcept {
            const size_type successor = lower_bound(0, pivots.size(), key, [&](size_type block) {
                return keys[start(block)];
            });
            if (successor == 0) return 0;

            // Equal keys can begin in the list before the first matching separator.
            const size_type block = successor - 1;
            const size_type offset = start(block) + 1;
            const auto list = keys.subspan(offset, std::min(block + 1, keys.size() - offset));
            if (list.empty()) return offset;
            const size_type minimum = wrap(pivots[block] + 1, list.size());
            return offset + lower_bound_in_list(list, minimum, key);
        }

        [[nodiscard]] std::optional<size_type> find(std::span<const Key> keys, Key key) const noexcept {
            // Separators are sorted, and the final list has its maximum at the physical end.
            if (keys.empty() || key < keys.front() || key > keys.back()) return std::nullopt;

            const auto [successor, matches_separator] = find_or_lower_bound(
                pivots.size(), key, [&](size_type block) { return keys[start(block)]; });
            if (matches_separator) return start(successor);

            // The range check guarantees a preceding separator when there is no match.
            const size_type block = successor - 1;
            const size_type offset = start(block) + 1;
            const auto list = keys.subspan(offset, std::min(block + 1, keys.size() - offset));
            if (list.empty() || key > list[pivots[block]]) return std::nullopt;

            const size_type minimum = wrap(pivots[block] + 1, list.size());
            const auto [rank, matches_list] = find_or_lower_bound(list.size(), key, [&](size_type i) {
                return list[wrap(minimum + i, list.size())];
            });
            if (matches_list) return offset + rank;
            return std::nullopt;
        }

        void normalize(std::span<Key> keys) noexcept {
            for (size_type block = 0; block < pivots.size(); ++block) {
                const size_type offset = start(block) + 1;
                const size_type length = std::min(block + 1, keys.size() - offset);
                const size_type split = pivots[block] + 1;
                if (split < length) {
                    Key* const begin = keys.data() + offset;
                    std::rotate(begin, begin + split, begin + length);
                    count_record_destinations(length);
                    pivots[block] = length - 1;
                }
            }
        }
    };

    std::vector<Key> keys_;
    Layout layout_;
};

} // namespace rotated_sort
