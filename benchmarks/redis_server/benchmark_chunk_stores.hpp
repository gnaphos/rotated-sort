#pragma once

#include <algorithm>
#include <cstdint>
#include <limits>
#include <numeric>
#include <span>
#include <stdexcept>
#include <utility>
#include <vector>

#ifdef RLS_BENCH_DIAGNOSTICS
#include "rotated_array.hpp"
#endif

template<class Key>
class PackedBenchStore {
public:
    explicit PackedBenchStore(std::size_t capacity) { reserve(capacity); }
    void reserve(std::size_t capacity) { records_.reserve(capacity); }
    auto size() const { return records_.size(); }
    bool empty() const { return records_.empty(); }
    Key select(std::size_t rank) const { return records_[rank]; }

#ifdef RLS_BENCH_DIAGNOSTICS
    rotated_sort::detail::BenchmarkBuffers benchmark_buffers() const {
        return {{{records_.size(), records_.capacity(), sizeof(Key)}, {0, 0, 0}}};
    }
#endif

    std::size_t lower_bound_rank(Key key) const {
        return std::lower_bound(records_.begin(), records_.end(), key) - records_.begin();
    }

    void insert(Key key) {
        if (empty() || records_.back() < key) {
            records_.push_back(key);
        } else {
            records_.insert(records_.begin() + lower_bound_rank(key), key);
        }
    }

    void erase(std::size_t rank) { records_.erase(records_.begin() + rank); }
    std::span<const Key> normalize() const { return records_; }

    template<class Visit>
    void for_each_sorted_span(std::size_t low, std::size_t high, Visit&& visit) const {
        visit(std::span<const Key>(records_).subspan(low, high - low));
    }

    static PackedBenchStore from_sorted(std::span<const Key> keys, std::size_t capacity) {
        PackedBenchStore store(capacity);
        store.records_.assign(keys.begin(), keys.end());
        return store;
    }

private:
    std::vector<Key> records_;
};

template<class Key>
class SlottedBenchStore {
public:
    using Slot = std::uint16_t;

    explicit SlottedBenchStore(std::size_t capacity) { reserve(capacity); }

    void reserve(std::size_t capacity) {
        constexpr auto max_slots = std::size_t{1} + std::numeric_limits<Slot>::max();
        if (capacity > max_slots) throw std::length_error("slotted chunk exceeds 16-bit slot capacity");
        records_.reserve(capacity);
        order_.reserve(capacity);
    }

    auto size() const { return order_.size(); }
    bool empty() const { return order_.empty(); }
    Key select(std::size_t rank) const { return records_[order_[rank]]; }

#ifdef RLS_BENCH_DIAGNOSTICS
    rotated_sort::detail::BenchmarkBuffers benchmark_buffers() const {
        return {{{records_.size(), records_.capacity(), sizeof(Key)},
                 {order_.size(), order_.capacity(), sizeof(Slot)}}};
    }
#endif

    std::size_t lower_bound_rank(Key key) const { return lower_bound(key) - order_.begin(); }

    void insert(Key key) {
        const auto position = empty() || records_[order_.back()] < key ? order_.end() : lower_bound(key);
        const auto slot = static_cast<Slot>(records_.size());
        records_.push_back(key);
        order_.insert(position, slot);
    }

    void erase(std::size_t rank) {
        const Slot removed = order_[rank];
        const auto last = static_cast<Slot>(records_.size() - 1);
        if (removed != last) {
            const auto moved = std::lower_bound(order_.begin(), order_.end(), records_.back(),
                [this](Slot slot, Key key) { return records_[slot] < key; });
            // Redis keeps one record per timestamp, so the packed keys are unique.
            records_[removed] = records_.back();
            *moved = removed;
        }
        records_.pop_back();
        order_.erase(order_.begin() + rank);
    }

    std::span<const Key> normalize() {
        auto sorted = copy_range(0, size(), records_.capacity());
        *this = std::move(sorted);
        return records_;
    }

    SlottedBenchStore copy_range(std::size_t low, std::size_t high, std::size_t capacity) const {
        SlottedBenchStore store(capacity);
        for (std::size_t i = low; i < high; ++i) store.records_.push_back(records_[order_[i]]);
        store.reset_order();
        return store;
    }

    template<class Visit>
    void for_each_sorted_span(std::size_t low, std::size_t high, Visit&& visit) const {
        for (std::size_t i = low; i < high; ++i) {
            visit(std::span<const Key>(&records_[order_[i]], 1));
        }
    }

    static SlottedBenchStore from_sorted(std::span<const Key> keys, std::size_t capacity) {
        SlottedBenchStore store(capacity);
        store.records_.assign(keys.begin(), keys.end());
        store.reset_order();
        return store;
    }

private:
    auto lower_bound(Key key) const -> typename std::vector<Slot>::const_iterator {
        return std::lower_bound(order_.begin(), order_.end(), key,
            [this](Slot slot, Key value) { return records_[slot] < value; });
    }

    void reset_order() {
        order_.resize(records_.size());
        std::iota(order_.begin(), order_.end(), Slot{0});
    }

    std::vector<Key> records_;
    std::vector<Slot> order_;
};
