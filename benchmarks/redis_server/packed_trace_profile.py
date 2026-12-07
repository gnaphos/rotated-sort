"""Sample movement for the benchmark's packed chunk layout."""

from bisect import bisect_right
from statistics import median


class PackedSeries:
    """Model the pinned uncompressed packed chunk routing, logical size, and splits."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.chunks = []
        self.starts = []
        self.capacities = []

    def add(self, stamp):
        if not self.chunks or stamp > self.chunks[-1][-1]:
            if not self.chunks or len(self.chunks[-1]) == self.capacities[-1]:
                self.chunks.append([])
                self.starts.append(stamp)
                self.capacities.append(self.capacity)
            self.chunks[-1].append(stamp)
            return None

        index = max(0, bisect_right(self.starts, stamp) - 1)
        chunk = self.chunks[index]
        if 5 * self.capacities[index] > 6 * self.capacity:
            # Redis splits before the upsert when logical capacity exceeds 120% of target.
            middle = (len(chunk) + 1) // 2
            tail = chunk[middle:]
            del chunk[middle:]
            self.capacities[index] = len(chunk)
            self.chunks.insert(index + 1, tail)
            self.starts.insert(index + 1, tail[0])
            self.capacities.insert(index + 1, len(tail))
            if stamp >= tail[0]:
                index += 1
                chunk = tail

        position = bisect_right(chunk, stamp)
        shifted = len(chunk) - position
        chunk.insert(position, stamp)
        self.starts[index] = chunk[0]
        self.capacities[index] = max(self.capacities[index], len(chunk))
        return shifted


def profile(rows, prefill, capacity):
    series = PackedSeries(capacity)
    stamps = [(event, index) for index, (event, _, _) in enumerate(rows)]
    for stamp in sorted(stamps[:prefill]):
        series.add(stamp)
    depths = []
    for stamp in stamps[prefill:]:
        shifted = series.add(stamp)
        if shifted is not None:
            depths.append(shifted)
    depths.sort()
    timed = len(rows) - prefill
    return {
        "records": timed,
        "late_records": len(depths),
        "late_pct": 100 * len(depths) / timed,
        "shift_p50_if_late": median(depths) if depths else None,
        "shift_p95_if_late": depths[(95 * len(depths) - 1) // 100] if depths else None,
        "shift_max": max(depths, default=0),
        "shifts_at_least_4096": sum(depth >= 4096 for depth in depths),
        "final_chunks": len(series.chunks),
    }
