from collections.abc import MutableSequence, Sequence
from functools import wraps
from operator import eq, ge, gt, index as as_index, le, lt, ne
from reprlib import recursive_repr

from ._chunked_layout import _ChunkedLayout


def identity(value):
    return value


def _mutating(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        if getattr(self, "_mutating", False):
            raise RuntimeError("cannot mutate a SortedList during a mutation")
        self._mutating = True
        try:
            return method(self, *args, **kwargs)
        finally:
            self._mutating = False

    return wrapped


def _compare(operation):
    def compare(self, other):
        if not isinstance(other, Sequence):
            return NotImplemented

        left_size = len(self)
        right_size = len(other)
        if left_size != right_size and operation in (eq, ne):
            return operation is ne

        for left, right in zip(self, other):
            if left != right:
                return operation(left, right)
        return operation(left_size, right_size)

    compare.__name__ = f"__{operation.__name__}__"
    return compare


class SortedList(MutableSequence):
    """A sorted mutable sequence of comparable objects, with duplicates."""

    _entry = staticmethod(identity)
    _value = staticmethod(identity)
    _order = None
    _layout_type = _ChunkedLayout

    def __new__(cls, iterable=None, key=None):
        if key is None:
            return object.__new__(cls)
        if cls is SortedList:
            return object.__new__(SortedKeyList)
        raise TypeError("inherit SortedKeyList for key argument")

    @_mutating
    def __init__(self, iterable=None, key=None):
        assert key is None
        self._layout = self._new_layout(None if iterable is None else sorted(iterable))

    def _new_layout(self, ordered=None):
        return self._layout_type(ordered, key=self._order)

    @property
    def key(self):
        return None

    def __len__(self):
        return len(self._layout)

    def _rank(self, index, message="list index out of range"):
        size = len(self)
        if size == 0:
            raise IndexError(message)
        rank = as_index(index)
        if rank < 0:
            rank += size
        if not 0 <= rank < size:
            raise IndexError(message)
        return rank

    def __getitem__(self, index):
        if isinstance(index, slice):
            start, stop, step = index.indices(len(self))
            if step == 1 and start == 0 and stop == len(self):
                return list(self)
            return [self._value(self._layout[rank]) for rank in range(start, stop, step)]
        return self._value(self._layout[self._rank(index)])

    def __iter__(self):
        entries = iter(self._layout)
        return entries if self._order is None else map(self._value, entries)

    def __reversed__(self):
        return self.islice(reverse=True)

    def _ordered_key(self, rank):
        entry = self._layout[rank]
        return entry if self._order is None else self._order(entry)

    def _left(self, key):
        return self._layout.bisect_left(key)

    def _right(self, key):
        return self._layout.bisect_right(key)

    @_mutating
    def add(self, value):
        """Insert value after any existing values with the same sort key."""
        self._layout.add(self._entry(value))

    @_mutating
    def update(self, iterable):
        incoming = sorted(map(self._entry, iterable), key=self._order)
        if not incoming:
            return
        if not self:
            self._layout = self._new_layout(incoming)
        elif len(incoming) * 4 >= len(self):
            ordered = list(self._layout)
            ordered.extend(incoming)
            ordered.sort(key=self._order)
            self._layout = self._new_layout(ordered)
        else:
            for entry in incoming:
                self._layout.add(entry)

    @_mutating
    def clear(self):
        self._layout = self._new_layout()

    def _find(self, value):
        rank = self._left(value)
        if rank < len(self) and self._layout[rank] == value:
            return rank
        return None

    def __contains__(self, value):
        return self._find(value) is not None

    @_mutating
    def discard(self, value):
        rank = self._find(value)
        if rank is not None:
            self._layout.erase_at(rank)

    @_mutating
    def remove(self, value):
        rank = self._find(value)
        if rank is None:
            raise ValueError(f"{value!r} is not in list")
        self._layout.erase_at(rank)

    @_mutating
    def pop(self, index=-1):
        rank = self._rank(index, "pop index out of range" if not self else "list index out of range")
        return self._value(self._layout.erase_at(rank))

    @_mutating
    def __delitem__(self, index):
        if not isinstance(index, slice):
            self._layout.erase_at(self._rank(index))
            return

        ranks = range(*index.indices(len(self)))
        if not ranks:
            return
        if len(self) <= 8 * len(ranks):
            self._layout = self._new_layout([entry for i, entry in enumerate(self._layout) if i not in ranks])
        else:
            for rank in reversed(ranks) if ranks.step > 0 else ranks:
                self._layout.erase_at(rank)

    def __setitem__(self, index, value):
        raise NotImplementedError("use ``del sl[index]`` and ``sl.add(value)`` instead")

    def append(self, value):
        raise NotImplementedError("use ``sl.add(value)`` instead")

    def extend(self, values):
        raise NotImplementedError("use ``sl.update(values)`` instead")

    def insert(self, index, value):
        raise NotImplementedError("use ``sl.add(value)`` instead")

    def reverse(self):
        raise NotImplementedError("use ``reversed(sl)`` instead")

    def bisect_left(self, value):
        return self._left(value)

    def bisect_right(self, value):
        return self._right(value)

    bisect = bisect_right

    def count(self, value):
        return self._right(value) - self._left(value)

    def index(self, value, start=None, stop=None):
        if self:
            start, stop, _ = slice(start, stop).indices(len(self))
            if start < stop:
                first = self._find(value)
                if first is not None:
                    if start <= first < stop:
                        return first
                    if first < start and start < self._right(value):
                        return start
        raise ValueError(f"{value!r} is not in list")

    def _iter_range(self, start, stop, reverse):
        layout = self._layout
        ranks = range(start, stop)
        if reverse:
            ranks = reversed(ranks)
        return (self._value(layout[rank]) for rank in ranks)

    def islice(self, start=None, stop=None, reverse=False):
        if not self:
            return iter(())
        start, stop, _ = slice(start, stop).indices(len(self))
        return self._iter_range(start, stop, reverse)

    def _irange(self, minimum, maximum, inclusive, reverse):
        if not self:
            return iter(())
        start = 0 if minimum is None else (self._left if inclusive[0] else self._right)(minimum)
        if start == len(self):
            return iter(())
        stop = len(self) if maximum is None else (self._right if inclusive[1] else self._left)(maximum)
        return self._iter_range(start, stop, reverse)

    def irange(self, minimum=None, maximum=None, inclusive=(True, True), reverse=False):
        return self._irange(minimum, maximum, inclusive, reverse)

    def _new_like(self, values):
        return type(self)(values)

    def copy(self):
        return self._new_like(self)

    __copy__ = copy

    def __add__(self, other):
        values = list(self)
        values.extend(other)
        return self._new_like(values)

    __radd__ = __add__

    def __iadd__(self, other):
        self.update(other)
        return self

    def __mul__(self, num):
        return self._new_like(list(self) * num)

    __rmul__ = __mul__

    @_mutating
    def __imul__(self, num):
        self._layout = self._new_layout(sorted(list(self._layout) * num, key=self._order))
        return self

    __eq__ = _compare(eq)
    __ne__ = _compare(ne)
    __lt__ = _compare(lt)
    __le__ = _compare(le)
    __gt__ = _compare(gt)
    __ge__ = _compare(ge)

    def __reduce__(self):
        return type(self), (list(self),)

    @recursive_repr()
    def __repr__(self):
        return f"{type(self).__name__}({list(self)!r})"

    def _check(self):
        size = len(self)
        self._layout._check()
        entries = list(self._layout)
        assert len(entries) == size
        for rank, entry in enumerate(entries):
            assert self._layout[rank] is entry
            if rank:
                assert not self._ordered_key(rank) < self._ordered_key(rank - 1)


class SortedKeyList(SortedList):
    """A sorted mutable sequence that caches a key for each original object."""

    def __new__(cls, iterable=None, key=identity):
        return object.__new__(cls)

    @_mutating
    def __init__(self, iterable=None, key=identity):
        ordered = [] if iterable is None else sorted(
            ((key(value), value) for value in iterable), key=self._order
        )
        self._key = key
        self._layout = self._new_layout(ordered)

    @property
    def key(self):
        return self._key

    @staticmethod
    def _order(entry):
        return entry[0]

    @staticmethod
    def _value(entry):
        return entry[1]

    def _entry(self, value):
        return self._key(value), value

    def _matching_ranks(self, value):
        if not self:
            return
        key = self._key(value)
        for rank in range(self._left(key), len(self)):
            entry_key, candidate = self._layout[rank]
            if entry_key != key:
                break
            if candidate == value:
                yield rank

    def _find(self, value):
        return next(self._matching_ranks(value), None)

    def count(self, value):
        return sum(1 for _ in self._matching_ranks(value))

    def index(self, value, start=None, stop=None):
        if self:
            start, stop, _ = slice(start, stop).indices(len(self))
            if start < stop:
                for rank in self._matching_ranks(value):
                    if rank >= stop:
                        break
                    if rank >= start:
                        return rank
        raise ValueError(f"{value!r} is not in list")

    def bisect_key_left(self, key):
        return self._left(key)

    def bisect_key_right(self, key):
        return self._right(key)

    bisect_key = bisect_key_right

    def bisect_left(self, value):
        return self._left(self._key(value))

    def bisect_right(self, value):
        return self._right(self._key(value))

    bisect = bisect_right

    def irange(self, minimum=None, maximum=None, inclusive=(True, True), reverse=False):
        minimum = self._key(minimum) if minimum is not None else None
        maximum = self._key(maximum) if maximum is not None else None
        return self.irange_key(minimum, maximum, inclusive, reverse)

    def irange_key(self, min_key=None, max_key=None, inclusive=(True, True), reverse=False):
        return self._irange(min_key, max_key, inclusive, reverse)

    def _new_like(self, values):
        return type(self)(values, key=self._key)

    def __reduce__(self):
        return type(self), (list(self), self._key)

    @recursive_repr()
    def __repr__(self):
        return f"{type(self).__name__}({list(self)!r}, key={self._key!r})"


SortedListWithKey = SortedKeyList
