"""Generate manuscript tables and plots from the Redis diagnostic trials."""

from decimal import Decimal, ROUND_HALF_UP
from itertools import product
from statistics import median

from prepare_plot_data import PAPER, latex_table
from prepare_replay_data import group_trials, rounded, row_macro


SIZES = (64, 256)
LAYOUTS = ("packed", "rotated", "slotted")
WORKLOADS = {
    "ocean-i": "Ocean I", "ocean-ii": "Ocean II", "citi-bike": "Citi Bike",
    "synthetic-near": "Synthetic near", "synthetic-deep": "Synthetic deep",
}
RANGE_SCENARIOS = (
    ("mixed", "timing", "Original mixed replay"),
    ("natural-snapshot", "timing", "Read-only, original boundaries"),
    ("matched-snapshot", "timing", "Read-only, identical boundaries"),
    ("mixed", "instrumented", "Mixed, ordinary scratch allocation"),
    ("mixed", "fixed-scratch", "Mixed, common scratch allocation"),
)
MODES = ("mixed", "natural-snapshot", "matched-snapshot")


def trial_median(case, layout, measure):
    return median(measure(row) for (_, name), row in case.items() if name == layout)


def divided(row, total, count):
    denominator = int(row[count])
    return int(row[total]) / denominator if denominator else 0


def insert_kib(row):
    return (int(row["insert_record_bytes"]) + int(row["insert_slot_bytes"])) / (int(row["writes"]) * 1024)


def write_tables(output, writes):
    headline, depth_and_memory, allocations = [], [], []
    for workload, kib in product(WORKLOADS, SIZES):
        case = writes[workload, kib]
        if kib == 256:
            packed_depth = trial_median(case, "packed", lambda row: divided(row, "depth_sum", "late_writes"))
            headline.append((WORKLOADS[workload], rounded(packed_depth),
                             *(rounded(trial_median(case, layout, insert_kib), 2) for layout in LAYOUTS)))
        for layout in LAYOUTS:
            label = (WORKLOADS[workload], kib, layout.title())
            depth = trial_median(case, layout, lambda row: divided(row, "depth_sum", "late_writes"))
            occupancy = trial_median(case, layout, lambda row: divided(row, "occupancy_ppm_sum", "writes"))
            rss = trial_median(case, layout, lambda row: int(row["rss_delta"]))
            depth_and_memory.append((*label, rounded(depth, 1), rounded(occupancy, 1, 10000),
                                     rounded(trial_median(case, layout, insert_kib), 2),
                                     rounded(trial_median(case, layout, lambda row: int(row["series_bytes"])), 2, 1024**2),
                                     rounded(rss, 2, 1024**2)))
            stages = []
            for count, elapsed in (("new_chunk_count", "new_chunk_ns"), ("buffer_growths", "growth_ns"),
                                   ("chunk_splits", "split_ns")):
                events = trial_median(case, layout, lambda row: int(row[count]))
                time = trial_median(case, layout, lambda row: divided(row, elapsed, count))
                stages.extend((rounded(events), rounded(time if events else None, 1, 1000)))
            growth_bytes = trial_median(case, layout, lambda row: divided(row, "growth_copy_bytes", "writes"))
            split_bytes = trial_median(case, layout, lambda row: divided(row, "split_copy_bytes", "writes"))
            allocations.append((*label, *stages, rounded(growth_bytes, 1), rounded(split_bytes, 1)))
    row_macro(output, "WriteDiagnosticHeadline", headline)
    row_macro(output, "WriteDepthMemoryRows", depth_and_memory)
    row_macro(output, "WriteAllocationRows", allocations)


def write_distribution_plots(output, writes):
    def late_depth_cdf(row, through):
        cumulative = sum(int(row[f"depth_bin_{i}"]) for i in range(through + 1))
        return 100 * (cumulative - int(row["writes"]) + int(row["late_writes"])) / int(row["late_writes"])

    depths = []
    for i in range(9):
        depths.append((i, *(trial_median(writes[workload, 256], "packed",
                                         lambda row: late_depth_cdf(row, i)) for workload in WORKLOADS)))
    latex_table(output, "DiagnosticDepthData", "x oceanI oceanII citi near deep", depths)
    occupancy = [(i * 10, *(100 * trial_median(writes["ocean-ii", 256], layout,
                                             lambda row: divided(row, f"occupancy_bin_{i}", "writes"))
                             for layout in LAYOUTS)) for i in range(11)]
    latex_table(output, "DiagnosticOccupancyData", "x packed rotated slotted", occupancy)


def range_tables(output, ranges):
    headline, phases, plot = [], [], []
    scenarios = tuple((256, *scenario) for scenario in RANGE_SCENARIOS)
    scenarios += ((64, "mixed", "timing", "Original mixed replay"),)
    for kib, mode, build, label in scenarios:
        case = ranges[kib, mode, build]
        times = [trial_median(case, layout, lambda row: Decimal(row["range_server_us"]))
                 for layout in LAYOUTS]
        headline.append((kib, label, *(time.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) for time in times)))
    labels = {"mixed": "Mixed", "natural-snapshot": "Original snapshot", "matched-snapshot": "Matched snapshot"}
    phase_fields = ("range_lookup_ns", "range_materialize_ns", "range_scratch_ns")
    for (kib, mode, build), case in sorted(ranges.items()):
        if build == "timing":
            continue
        label = "Mixed, common buffer" if build == "fixed-scratch" else labels[mode]
        for layout in LAYOUTS:
            fields = ("range_chunks", "range_rows", "range_scratch_grows", "range_scratch_requested_bytes",
                      *phase_fields)
            units = (1, 1, 1, 1024, 1000, 1000, 1000)
            measured = [trial_median(case, layout, lambda row: divided(row, field, "range_calls"))
                        for field in fields]
            phases.append((kib, label, layout.title(),
                           *(rounded(value, 2, unit) for value, unit in zip(measured, units))))
    for build, layout in product(("instrumented", "fixed-scratch"), LAYOUTS):
        case = ranges[256, "mixed", build]
        components = [trial_median(case, layout, lambda row: divided(row, field, "range_calls") / 1000)
                      for field in phase_fields]
        server = trial_median(case, layout, lambda row: float(row["range_server_us"]))
        plot.append((len(plot) + 1, *components, server - sum(components)))
    row_macro(output, "RangeDiagnosticHeadline", headline)
    row_macro(output, "RangePhaseRows", phases)
    latex_table(output, "DiagnosticRangeData", "x lookup materialize scratch other", plot)


def main():
    writes = group_trials("redis-write-costs-arm64-trials.csv", ("workload", "chunk_kib"),
                          product(WORKLOADS, SIZES), 3, LAYOUTS)
    range_cases = (*product(SIZES, MODES, ("timing", "instrumented")), (256, "mixed", "fixed-scratch"))
    ranges = group_trials("redis-citibike-range-diagnostics-arm64-trials.csv", ("chunk_kib", "mode", "build"),
                          range_cases, 6, LAYOUTS)
    with (PAPER / "figures/diagnostic-data.tex").open("w") as output:
        print("% Generated by prepare_diagnostic_data.py from the diagnostic trial CSVs.", file=output)
        write_tables(output, writes)
        write_distribution_plots(output, writes)
        range_tables(output, ranges)


if __name__ == "__main__":
    main()
