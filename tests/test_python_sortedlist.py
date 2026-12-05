import copy
import operator
import pickle
import random
import unittest
from bisect import bisect_left, bisect_right
from collections.abc import MutableSequence
from dataclasses import dataclass

from rotated_sortedlist import SortedKeyList, SortedList, SortedListWithKey
from rotated_sortedlist._chunked_layout import _ChunkedLayout
from rotated_sortedlist._layout import _Layout

try:
    from sortedcontainers import SortedKeyList as ReferenceKeyList
    from sortedcontainers import SortedList as ReferenceList
except ImportError:
    ReferenceKeyList = ReferenceList = None


@dataclass(frozen=True)
class Record:
    priority: int
    name: str


class LayoutTests(unittest.TestCase):
    def test_rank_insertions_and_reverse_carries(self):
        randomizer = random.Random(5)
        layout = _Layout()
        expected = []
        for step in range(25_000):
            if expected and randomizer.random() < 0.42:
                rank = randomizer.randrange(len(expected))
                self.assertIs(layout.erase_at(rank), expected.pop(rank))
            else:
                rank = randomizer.randrange(len(expected) + 1)
                entry = object()
                layout.insert_at(rank, entry)
                expected.insert(rank, entry)
            if step % 91 == 0:
                self.assertEqual(list(layout), expected)
                self.assertEqual([layout[i] for i in range(len(expected))], expected)
        while expected:
            rank = len(expected) // 2
            self.assertIs(layout.erase_at(rank), expected.pop(rank))
        self.assertEqual(layout.entries, [])
        self.assertEqual(layout.pivots, [])


class ChunkedLayoutTests(unittest.TestCase):
    def test_carry_split_and_merge_keep_unrelated_chunks(self):
        class SmallChunks(_ChunkedLayout):
            _capacity = 8

        expected = list(range(0, 24, 2))
        layout = SmallChunks(expected)
        first, middle, last = layout._chunks
        for value in (9, 11, 13, 13):
            layout.add(value)
            expected.insert(bisect_right(expected, value), value)
            self.assertEqual(layout[6], expected[6])
        self.assertEqual(layout._chunks, [first, middle, last])

        layout.add(10)
        expected.insert(bisect_right(expected, 10), 10)
        self.assertEqual(len(layout._chunks), 4)
        self.assertIs(layout._chunks[0], first)
        self.assertIs(layout._chunks[-1], last)
        self.assertEqual(list(layout), expected)

        for _ in range(3):
            self.assertEqual(layout.erase_at(4), expected.pop(4))
        self.assertEqual(len(layout._chunks), 3)
        self.assertIs(layout._chunks[0], first)
        self.assertIs(layout._chunks[-1], last)
        self.assertEqual([layout[i] for i in range(len(layout))], expected)
        layout._check()

    def test_sparse_chunk_redistributes_when_neighbor_is_full(self):
        class SmallChunks(_ChunkedLayout):
            _capacity = 8

        layout = SmallChunks()
        for value in range(16):
            layout.add(value)
        self.assertEqual(layout[2], 2)
        for value in range(7):
            self.assertEqual(layout.erase_at(0), value)
        self.assertEqual(list(map(len, layout._chunks)), [4, 5])
        self.assertEqual([layout[i] for i in range(len(layout))], list(range(7, 16)))
        layout._check()

    def test_rank_index_after_appends_and_mixed_mutations(self):
        expected = list(range(0, 1024, 2))
        layout = _ChunkedLayout(expected)
        self.assertEqual(layout[200], expected[200])
        for value in range(1024, 7000):
            layout.add(value)
            expected.append(value)
        layout._check()

        rng = random.Random(71)
        for step in range(8000):
            if rng.randrange(3):
                value = rng.randrange(-1000, 8000)
                layout.add(value)
                expected.insert(bisect_right(expected, value), value)
            else:
                rank = rng.randrange(len(expected))
                self.assertEqual(layout.erase_at(rank), expected.pop(rank))
            rank = rng.randrange(len(expected))
            self.assertEqual(layout[rank], expected[rank])
            probe = rng.randrange(-1000, 8000)
            self.assertEqual(layout.bisect_left(probe), bisect_left(expected, probe))
            self.assertEqual(layout.bisect_right(probe), bisect_right(expected, probe))
            if step % 181 == 0:
                layout._check()
                self.assertEqual(list(layout), expected)

        while expected:
            self.assertEqual(layout.erase_at(len(layout) - 1), expected.pop())
        layout._check()
        layout.add(3)
        self.assertEqual(layout[0], 3)


class PublicApiTests(unittest.TestCase):
    def test_python_sequence_behavior(self):
        values = SortedList([4, 1, 2, 1, 3])
        self.assertIsInstance(values, MutableSequence)
        self.assertEqual(values, [1, 1, 2, 3, 4])
        self.assertEqual(values[-1], 4)
        self.assertEqual(values[::-2], [4, 2, 1])
        self.assertEqual(list(reversed(values)), [4, 3, 2, 1, 1])
        self.assertEqual(list(values.islice(-4, -1, reverse=True)), [3, 2, 1])
        self.assertEqual(list(values.irange(1, 4, (False, False), reverse=True)), [3, 2])
        self.assertEqual(values.index(1, 1), 1)
        self.assertEqual(values.count(1), 2)
        self.assertEqual(values.bisect_left(1), 0)
        self.assertEqual(values.bisect(1), 2)

        values.discard(40)
        with self.assertRaisesRegex(ValueError, "40 is not in list"):
            values.remove(40)
        self.assertEqual(values.pop(-2), 3)
        values.remove(1)
        del values[::-2]
        self.assertEqual(list(values), [2])
        values.clear()
        with self.assertRaisesRegex(IndexError, "pop index out of range"):
            values.pop()

    def test_keyed_objects_keep_identity_and_tie_order(self):
        source = [Record(20, "c"), Record(10, "a"), Record(10, "b")]
        values = SortedList(source, key=operator.attrgetter("priority"))
        self.assertIsInstance(values, SortedKeyList)
        self.assertIs(SortedListWithKey, SortedKeyList)
        self.assertIs(values[0], source[1])
        self.assertIs(values[1], source[2])
        late_tie = Record(10, "d")
        values.add(late_tie)
        self.assertIs(values[2], late_tie)
        self.assertEqual(list(values.irange_key(10, 10)), [source[1], source[2], late_tie])
        self.assertEqual(values.bisect_key_left(10), 0)
        self.assertEqual(values.bisect_key(10), 3)
        self.assertEqual(values.index(late_tie, -2), 2)
        self.assertEqual(values.count(late_tie), 1)
        self.assertNotIn(Record(10, "missing"), values)
        self.assertIs(values.pop(1), source[2])
        values._check()

    def test_equal_keys_across_multiple_chunks(self):
        tied = [Record(10, str(index)) for index in range(300)]
        first, last = Record(5, "first"), Record(20, "last")
        values = SortedList([first, *tied, last], key=operator.attrgetter("priority"))
        extra = Record(10, "extra")
        values.add(extra)
        self.assertEqual(values.bisect_key_left(10), 1)
        self.assertEqual(values.bisect_key_right(10), 302)
        self.assertEqual(list(values.irange_key(10, 10)), [*tied, extra])
        self.assertIs(values[301], extra)
        values.remove(tied[277])
        self.assertEqual(values.index(extra), 300)
        self.assertIs(values.pop(300), extra)
        self.assertIs(values[-1], last)
        values._check()

    def test_arithmetic_copy_pickle_and_comparisons(self):
        values = SortedKeyList([3, 1, 2], key=operator.neg)
        self.assertEqual(repr(values), "SortedKeyList([3, 2, 1], key=<built-in function neg>)")
        for result in (values.copy(), copy.copy(values), copy.deepcopy(values),
                       pickle.loads(pickle.dumps(values))):
            self.assertIs(type(result), SortedKeyList)
            self.assertIs(result.key, operator.neg)
            self.assertEqual(list(result), [3, 2, 1])

        self.assertEqual(list(values + [0, 4]), [4, 3, 2, 1, 0])
        self.assertEqual(list([0, 4] + values), [4, 3, 2, 1, 0])
        self.assertEqual(list(2 * values), [3, 3, 2, 2, 1, 1])
        same = values
        values += [4]
        values *= 2
        self.assertIs(values, same)
        self.assertEqual(values, [4, 4, 3, 3, 2, 2, 1, 1])
        self.assertLess(values, [5])
        self.assertGreater(values, [4])
        self.assertLessEqual(values, list(values))
        self.assertGreaterEqual(values, list(values))
        self.assertNotEqual(values, object())
        with self.assertRaises(TypeError):
            values < object()
        with self.assertRaises(TypeError):
            hash(values)

    def test_positional_mutation_is_rejected(self):
        values = SortedList([1, 2, 3])
        for operation in (
            lambda: values.append(4),
            lambda: values.extend([4]),
            lambda: values.insert(0, 4),
            lambda: values.reverse(),
            lambda: operator.setitem(values, 0, 4),
        ):
            with self.assertRaises(NotImplementedError):
                operation()
        self.assertEqual(values, [1, 2, 3])

    def test_failing_comparison_leaves_insertion_atomic(self):
        class FailingKey:
            def __lt__(self, other):
                if other != 19:
                    raise ValueError("comparison failed")
                return True

        values = SortedList(range(20))
        with self.assertRaisesRegex(ValueError, "comparison failed"):
            values.add(FailingKey())
        self.assertEqual(values, list(range(20)))
        values._check()

    def test_mutation_from_key_callback_is_rejected(self):
        def key(value):
            if value == 3:
                values.clear()
            return value

        values = SortedList([1, 2], key=key)
        with self.assertRaisesRegex(RuntimeError, "during a mutation"):
            values.add(3)
        self.assertEqual(values, [1, 2])
        values.add(4)
        self.assertEqual(values, [1, 2, 4])

    def test_cached_keys_and_callbacks_on_empty_collection(self):
        extracted = []

        def key(value):
            extracted.append(value)
            return -value

        values = SortedKeyList(key=key)
        self.assertEqual(values.bisect_left(9), 0)
        self.assertEqual(list(values.irange(8, 7)), [])
        self.assertEqual(extracted, [9, 8, 7])
        values.update([3, 1, 2])
        values.add(2)
        snapshot = list(extracted)
        self.assertEqual(list(values), [3, 2, 2, 1])
        self.assertEqual(values[2], 2)
        self.assertEqual(extracted, snapshot)


@unittest.skipIf(ReferenceList is None, "install sortedcontainers==2.4.0 for differential tests")
class UpstreamTests(unittest.TestCase):
    def test_public_method_surface(self):
        for actual, expected in ((SortedList, ReferenceList), (SortedKeyList, ReferenceKeyList)):
            covered = {name for name in dir(actual) if not name.startswith("_")}
            official = {name for name in dir(expected) if not name.startswith("_")}
            # Upstream's tuning constant applies to its own split-and-merge layout.
            self.assertEqual(covered, official - {"DEFAULT_LOAD_FACTOR"})

    def test_mixed_operations(self):
        for key in (None, abs, operator.neg):
            for seed in range(7):
                randomizer = random.Random(seed)
                actual = SortedList(key=key)
                expected = ReferenceList(key=key)
                for step in range(4000):
                    action = randomizer.randrange(9)
                    value = randomizer.randrange(-50, 50)
                    if not actual or action < 3:
                        for values in (actual, expected):
                            values.add(value)
                    elif action == 3:
                        index = randomizer.randrange(-len(actual), len(actual))
                        self.assertEqual(actual.pop(index), expected.pop(index))
                    elif action == 4:
                        for values in (actual, expected):
                            values.discard(value)
                    elif action == 5:
                        incoming = randomizer.choices(range(-50, 50), k=randomizer.randrange(15))
                        for values in (actual, expected):
                            values.update(incoming)
                    elif action == 6:
                        removal = slice(None, None, randomizer.choice([-19, 19]))
                        for values in (actual, expected):
                            del values[removal]
                    elif action == 7:
                        for name in ("count", "bisect_left", "bisect_right", "__contains__"):
                            self.assertEqual(getattr(actual, name)(value), getattr(expected, name)(value))
                        bounds = sorted(randomizer.choices(range(-50, 50), k=2), key=key)
                        self.assertEqual(list(actual.irange(*bounds)), list(expected.irange(*bounds)))
                    else:
                        window = slice(-5, -1, 2)
                        self.assertEqual(actual[window], expected[window])
                        self.assertEqual(list(actual.islice(-10, -2, reverse=True)),
                                         list(expected.islice(-10, -2, reverse=True)))
                        target = expected[randomizer.randrange(len(expected))]
                        self.assertEqual(actual.index(target), expected.index(target))
                    self.assertEqual(list(actual), list(expected), (key, seed, step))
                    if step % 100 == 0:
                        actual._check()


if __name__ == "__main__":
    unittest.main()
