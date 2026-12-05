from bisect import bisect_left, bisect_right
from itertools import chain

from ._layout import _Layout


def _prefix_sum(index, stop):
    total = 0
    while stop:
        total += index[stop]
        stop -= stop & -stop
    return total


class _ChunkedLayout:
    """Bounded rotated arrays indexed by maximum key and by cumulative length."""

    __slots__ = ("_chunks", "_maxes", "_counts", "_size", "_order")

    _capacity = 128
    _chunk_type = _Layout

    def __init__(self, ordered=None, *, key=None):
        self._order = key
        self._size = len(ordered) if ordered is not None else 0
        load = self._capacity // 2
        self._chunks = [
            self._chunk_type(ordered[start:start + load])
            for start in range(0, self._size, load)
        ]
        self._maxes = [
            self._sort_key(ordered[min(start + load, self._size) - 1])
            for start in range(0, self._size, load)
        ]
        self._counts = None

    def __len__(self):
        return self._size

    def __iter__(self):
        return chain.from_iterable(self._chunks)

    def _sort_key(self, entry):
        return entry if self._order is None else self._order(entry)

    def _count_index(self):
        # A one-based Fenwick tree over all chunks except the tail. Its
        # length can grow incrementally when a new tail opens.
        if self._counts is None:
            index = [0, *map(len, self._chunks[:-1])]
            for pos in range(1, len(index)):
                parent = pos + (pos & -pos)
                if parent < len(index):
                    index[parent] += index[pos]
            self._counts = index
        return self._counts

    def _change_count(self, chunk_index, change):
        index = self._counts
        if index is not None:
            pos = chunk_index + 1
            while pos < len(index):
                index[pos] += change
                pos += pos & -pos

    def _locate(self, rank):
        tail_start = self._size - len(self._chunks[-1])
        if rank >= tail_start:
            return len(self._chunks) - 1, rank - tail_start

        index = self._count_index()
        pos = 0
        step = 1 << ((len(index) - 1).bit_length() - 1)
        while step:
            candidate = pos + step
            if candidate < len(index) and index[candidate] <= rank:
                pos = candidate
                rank -= index[pos]
            step >>= 1
        return pos, rank

    def __getitem__(self, rank):
        chunk, offset = self._locate(rank)
        return self._chunks[chunk][offset]

    def _rank_before(self, chunk):
        if chunk == 0:
            return 0
        if chunk == len(self._chunks) - 1:
            return self._size - len(self._chunks[-1])
        return _prefix_sum(self._count_index(), chunk)

    def bisect_left(self, key):
        chunk = bisect_left(self._maxes, key)
        if chunk == len(self._chunks):
            return self._size
        return self._rank_before(chunk) + bisect_left(self._chunks[chunk], key, key=self._order)

    def bisect_right(self, key):
        chunk = bisect_right(self._maxes, key)
        if chunk == len(self._chunks):
            return self._size
        return self._rank_before(chunk) + bisect_right(self._chunks[chunk], key, key=self._order)

    def _replace_chunks(self, start, stop, entries):
        if len(entries) > self._capacity:
            mid = len(entries) // 2
            ordered = [entries[:mid], entries[mid:]]
        else:
            ordered = [entries]
        chunks = [self._chunk_type(part) for part in ordered]
        maxes = [self._sort_key(part[-1]) for part in ordered]
        new_chunks = self._chunks[:start] + chunks + self._chunks[stop:]
        new_maxes = self._maxes[:start] + maxes + self._maxes[stop:]
        self._chunks = new_chunks
        self._maxes = new_maxes
        self._counts = None

    def _append(self, entry, key):
        chunks = self._chunks
        if chunks and len(chunks[-1]) < self._capacity:
            tail = chunks[-1]
            tail.insert_at(len(tail), entry)
            self._maxes[-1] = key
        else:
            index = self._counts
            count = None
            if chunks and index is not None:
                pos = len(index)
                parent = pos - (pos & -pos)
                count = len(chunks[-1]) + _prefix_sum(index, pos - 1) - _prefix_sum(index, parent)
            new_chunk = self._chunk_type([entry])
            self._maxes.append(key)
            try:
                chunks.append(new_chunk)
                if count is not None:
                    index.append(count)
            except BaseException:
                if len(chunks) == len(self._maxes):
                    chunks.pop()
                self._maxes.pop()
                raise

    def add(self, entry):
        key = self._sort_key(entry)
        if not self._maxes or not key < self._maxes[-1]:
            self._append(entry, key)
        else:
            index = bisect_right(self._maxes, key, hi=len(self._maxes) - 1)
            chunk = self._chunks[index]
            offset = bisect_right(chunk, key, key=self._order)
            if len(chunk) == self._capacity:
                entries = list(chunk)
                entries.insert(offset, entry)
                self._replace_chunks(index, index + 1, entries)
            else:
                chunk.insert_at(offset, entry)
                self._change_count(index, 1)
        self._size += 1

    def erase_at(self, rank):
        index, offset = self._locate(rank)
        chunk = self._chunks[index]
        remaining = len(chunk) - 1
        last = index == len(self._chunks) - 1
        if last and remaining == 0:
            removed = chunk[0]
            self._chunks.pop()
            self._maxes.pop()
            if self._counts is not None and self._chunks:
                self._counts.pop()
        elif not last and remaining < self._capacity // 4:
            entries = list(chunk)
            removed = entries.pop(offset)
            entries.extend(self._chunks[index + 1])
            self._replace_chunks(index, index + 2, entries)
        else:
            removed = chunk.erase_at(offset)
            if offset == remaining:
                self._maxes[index] = self._sort_key(chunk[remaining - 1])
            self._change_count(index, -1)
        self._size -= 1
        return removed

    def _check(self):
        assert len(self._chunks) == len(self._maxes)
        if self._counts is not None:
            assert len(self._counts) == max(1, len(self._chunks))
        assert sum(map(len, self._chunks)) == self._size
        start = 0
        for index, (chunk, maximum) in enumerate(zip(self._chunks, self._maxes)):
            assert 0 < len(chunk) <= self._capacity
            assert self._sort_key(chunk[len(chunk) - 1]) is maximum
            chunk._check()
            if self._counts is not None and index:
                assert _prefix_sum(self._counts, index) == start
            start += len(chunk)
