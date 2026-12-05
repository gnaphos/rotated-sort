from math import isqrt


def _start(block):
    return block * (block + 3) // 2


def _block(rank):
    return (isqrt(8 * rank + 9) - 3) // 2


class _Layout:
    """One array partitioned into a separator and a circular list per block."""

    __slots__ = ("entries", "pivots")

    def __init__(self, ordered=None):
        self.entries = [] if ordered is None else ordered
        size = len(self.entries)
        blocks = _block(size - 1) + 1 if size else 0
        # Each pivot points to the last item in its list's logical order.
        self.pivots = [max(0, min(b + 1, size - _start(b) - 1) - 1) for b in range(blocks)]

    def __len__(self):
        return len(self.entries)

    def _check(self):
        size = len(self.entries)
        assert len(self.pivots) == (_block(size - 1) + 1 if size else 0)
        for block, pivot in enumerate(self.pivots):
            length = min(block + 1, size - _start(block) - 1)
            assert 0 <= pivot < max(1, length)
        if self.pivots:
            assert self.pivots[-1] == max(0, size - _start(len(self.pivots) - 1) - 2)

    def __getitem__(self, rank):
        block = _block(rank)
        base = _start(block)
        relative = rank - base
        if relative == 0:
            return self.entries[base]
        length = min(block + 1, len(self.entries) - base - 1)
        slot = (self.pivots[block] + relative) % length
        return self.entries[base + 1 + slot]

    def __iter__(self):
        entries = self.entries
        for block, pivot in enumerate(self.pivots):
            base = _start(block)
            yield entries[base]
            length = min(block + 1, len(entries) - base - 1)
            if length:
                first = base + 1
                split = first + pivot + 1
                yield from entries[split:first + length]
                yield from entries[first:split]

    def _push(self, block, offset, entry):
        """Insert by rank into a full block and pass its largest entry right."""
        entries = self.entries
        base = _start(block)
        if offset == 0:
            entries[base], entry = entry, entries[base]
            offset = 1

        length = block + 1
        first = base + 1
        pivot = self.pivots[block]
        last = first + pivot
        outgoing = entries[last]
        if offset == 1:
            entries[last] = entry
            self.pivots[block] = (pivot - 1) % length
            return outgoing

        target = first + (pivot + offset) % length
        if target < last:
            entries[target + 1:last + 1] = entries[target:last]
        elif target > last:
            end = first + length
            entries[first + 1:last + 1] = entries[first:last]
            entries[first] = entries[end - 1]
            entries[target + 1:end] = entries[target:end - 1]
        entries[target] = entry
        return outgoing

    def insert_at(self, rank, entry):
        entries = self.entries
        size = len(entries)
        blocks = len(self.pivots)
        opens_block = size == _start(blocks)
        if opens_block:
            self.pivots.append(0)
        try:
            entries.append(entry)
        except BaseException:
            if opens_block:
                self.pivots.pop()
            raise

        if rank == size:
            if not opens_block:
                self.pivots[-1] = size - _start(blocks - 1) - 1
            return

        first_block = _block(rank)
        stop = blocks if opens_block else blocks - 1
        for block in range(first_block, stop):
            offset = rank - _start(block) if block == first_block else 0
            entry = self._push(block, offset, entry)

        if opens_block:
            entries[size] = entry
        else:
            base = _start(blocks - 1)
            target = rank if first_block == blocks - 1 else base
            entries[target + 1:size + 1] = entries[target:size]
            entries[target] = entry
            self.pivots[-1] = size - base - 1

    def _pull(self, block, offset, entry):
        """Fill a vacancy in a full block with the next block's separator."""
        entries = self.entries
        base = _start(block)
        first = base + 1
        length = block + 1
        pivot = self.pivots[block]
        minimum = (pivot + 1) % length
        if offset == 0:
            entries[base] = entries[first + minimum]
            offset = 1

        if offset == 1:
            entries[first + minimum] = entry
            self.pivots[block] = minimum
            return

        target = first + (pivot + offset) % length
        last = first + pivot
        if target < last:
            entries[target:last] = entries[target + 1:last + 1]
        elif target > last:
            end = first + length
            entries[target:end - 1] = entries[target + 1:end]
            entries[end - 1] = entries[first]
            entries[first:last] = entries[first + 1:last + 1]
        entries[last] = entry

    def erase_at(self, rank):
        removed = self[rank]
        target = _block(rank)
        last = len(self.pivots) - 1
        base = _start(last)
        for block in range(target, last):
            offset = rank - _start(block) if block == target else 0
            self._pull(block, offset, self.entries[_start(block + 1)])

        self.entries.pop(rank if target == last else base)
        if len(self.entries) == base:
            self.pivots.pop()
            if self.pivots:
                # A full rotated block has become the final, physically sorted block.
                first = _start(last - 1) + 1
                split = first + self.pivots[-1] + 1
                if split < base:
                    self.entries[first:base] = self.entries[split:base] + self.entries[first:split]
                self.pivots[-1] = base - first - 1
        else:
            self.pivots[-1] = max(0, len(self.entries) - base - 2)
        return removed
