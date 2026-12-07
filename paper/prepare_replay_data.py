"""Generate paper tables and plots for matched synthetic and observed Redis replays."""

import csv
import json
from collections import defaultdict
from itertools import product
from statistics import median
import sys

from prepare_plot_data import PAPER, RESULTS, latex_table, read_rows

sys.path.insert(0, str(RESULTS.parent))
from packed_trace_profile import profile


STOCK, PACKED, ROTATED, SLOTTED = LAYOUTS = ("stock", "packed-batched", "rotated-batched", "slotted-batched")
COMPRESSED = "stock-compressed"
FILE = "trace-file-order"
EVENT = "trace-event-ascending"
DASH = r"\textemdash"
SOURCES = (
    ("Ocean I", "redis-ooi-glider-arm64-trials.csv", 6, (64, 256), (FILE,), LAYOUTS),
    ("Ocean II", "redis-ooi-g1135-arm64-trials.csv", 6, (64, 256), (EVENT,), LAYOUTS),
    ("Citi Bike", "redis-citibike-jc-202606-arm64-trials.csv", 6, (64, 256), (EVENT,), LAYOUTS),
    ("Binance", "redis-tardis-binance-futures-arm64-trials.csv", 6, (4, 64, 256), (FILE,), (*LAYOUTS, COMPRESSED)),
    ("NOAA temperatures", "redis-madis-compressed-temperature-arm64-trials.csv", 12, (4, 64),
     (FILE, EVENT), (*LAYOUTS, COMPRESSED)),
    ("NOAA original", "redis-madis-metar-20261204-00-arm64-trials.csv", 12, (4, 64), (FILE, EVENT), LAYOUTS),
    ("NOAA ordinal", "redis-madis-compressed-ordinal-arm64-trials.csv", 6, (4, 64), (FILE, EVENT),
     (ROTATED, COMPRESSED)),
)


def group_trials(filename, fields, expected_cases, trials, layouts):
    cases = defaultdict(dict)
    for row in read_rows(filename):
        case = tuple(int(row[k]) if k in {"chunk_kib", "range_every", "late_pct"} else row[k] for k in fields)
        trial = (int(row["trial"]), row["layout"])
        if trial in cases[case]:
            raise ValueError(f"duplicate {filename} row for {case}, {trial}")
        cases[case][trial] = row
    expected_runs = set(product(range(1, trials + 1), layouts))
    if set(cases) != set(expected_cases) or any(set(case) != expected_runs for case in cases.values()):
        raise ValueError(f"missing or unexpected runs in {filename}")
    return cases


def metric(case, layout, field):
    values = [float(row[field]) for (_, name), row in case.items() if name == layout]
    return median(values) if values else None


def paired_gain(case, baseline=PACKED):
    return median(100 * (float(row["commands_per_second"]) /
                         float(case[trial, baseline]["commands_per_second"]) - 1)
                  for (trial, name), row in case.items() if name == ROTATED)


def rounded(value, digits=0, divisor=1):
    return DASH if value is None else f"{value / divisor:,.{digits}f}"


def rates(case, layouts=LAYOUTS):
    return [rounded(metric(case, layout, "commands_per_second"), 1, 1000) for layout in layouts]


def row_macro(output, name, rows):
    print(f"\\newcommand{{\\{name}}}{{%", file=output)
    for row in rows:
        print(" & ".join(str(value) for value in row) + r" \\%", file=output)
    print("}", file=output)


def observed_tables(output, observed):
    full, headline, memory = [], [], []
    for name, _, _, _, ties, _ in SOURCES:
        cases = observed[name]
        for (kib, every, order), case in sorted(cases.items()):
            full.append((name, kib, "W" if every == 0 else "R10", "F" if order == FILE else "E",
                         *rates(case, (*LAYOUTS, COMPRESSED))))
        if name in ("Ocean I", "Ocean II", "Citi Bike"):
            for kib in (64, 256):
                case = cases[kib, 0, ties[0]]
                headline.append((name, kib, *rates(case)))
            case = cases[256, 0, ties[0]]
            memory.append((name, *[rounded(metric(case, layout, "series_bytes"), divisor=1024)
                                   for layout in LAYOUTS]))
    row_macro(output, "ObservedReplayRows", full)
    row_macro(output, "FieldWriteRows", headline)
    row_macro(output, "FieldMemoryRows", memory)

    compression = []
    for i, (name, samples) in enumerate((("NOAA temperatures", 7954), ("Binance", 49152)), 1):
        case = observed[name][4, 0, FILE]
        compression.append((i, metric(case, COMPRESSED, "commands_per_second") / 1000,
                            metric(case, ROTATED, "commands_per_second") / 1000,
                            metric(case, COMPRESSED, "series_bytes") / samples,
                            metric(case, ROTATED, "series_bytes") / samples))
    latex_table(output, "CompressionPlotData", "x compressed rotated compressedBytes rotatedBytes", compression)


def depth_tables(output, observed):
    rows, plots = [], []
    with (RESULTS / "madis-metar-20261204-00-temperature.csv").open(newline="") as source:
        noaa = [(int(row["event_time_ms"]), int(row["arrival_time_ms"]), float(row["value"]))
                for row in csv.DictReader(source)]
    noaa.sort(key=lambda row: row[1])
    profiles = [("NOAA", {"packed_64_kib": profile(noaa, 4227, 64 * 64)})]
    for name, path in (("Ocean I", "ooi-glider-arrival-profile.json"),
                       ("Ocean II", "ooi-glider-g1135-arrival-profile.json"),
                       ("Citi Bike", "citibike-jc-202606-arrival-profile.json")):
        profiles.append((name, json.loads((RESULTS / path).read_text())))
    market = json.loads((RESULTS / "tardis-trade-arrival-profiles.json").read_text())
    assert sum(record["day"]["late_records"] for record in market) == 0
    binance = market[0]["window"]
    profiles.append(("Binance", {"packed_64_kib": binance, "packed_256_kib": binance}))

    for name, summaries in profiles:
        sample = summaries["packed_64_kib"]
        values = []
        for kib in (64, 256):
            scoped = summaries.get(f"packed_{kib}_kib", {})
            values.extend(rounded(scoped.get(field)) for field in ("shift_p50_if_late", "shift_p95_if_late"))
        rows.append((name, rounded(sample["records"]), rounded(sample["late_pct"], 1), *values))
        if name in ("Ocean I", "Ocean II", "Citi Bike"):
            cases = observed[name]
            ties = FILE if name == "Ocean I" else EVENT
            depth = summaries["packed_256_kib"]
            plots.append((len(plots) + 1, depth["shift_p50_if_late"], depth["shift_p95_if_late"],
                          f"{paired_gain(cases[256, 0, ties]):.5f}", f"{paired_gain(cases[256, 10, ties]):.5f}"))
    row_macro(output, "TraceDepthRows", rows)
    latex_table(output, "FieldDepthPlotData", "y median p95 writes mixed", plots)


def synthetic_tables(output):
    sizes, shares, mixes, depths, patterns = (64, 256), (10, 50), (0, 10), ("near", "deep"), ("scattered", "burst")
    cases = group_trials("redis-backfill-patterns-arm64-trials.csv",
                         ("chunk_kib", "late_pct", "range_every", "lag_band", "pattern"),
                         product(sizes, shares, mixes, depths, patterns), 6, LAYOUTS)
    for every, macro in ((0, "PatternWrites"), (10, "PatternMixed")):
        data = []
        for x, (depth, pattern) in enumerate(product(depths, patterns), 1):
            data.append((x, *[f"{paired_gain(cases[kib, 50, every, depth, pattern]):.5f}" for kib in sizes]))
        latex_table(output, macro, "x small large", data)

    rows = []
    for kib, pct, every, depth, pattern in product(sizes, shares, mixes, depths, patterns):
        case = cases[kib, pct, every, depth, pattern]
        rows.append((kib, pct, "W" if every == 0 else "R10", depth.title(), pattern.title(), *rates(case),
                     f"{paired_gain(case):+.1f}"))
    row_macro(output, "PatternReplayRows", rows)


def main():
    observed = {}
    for name, filename, trials, sizes, ties, layouts in SOURCES:
        observed[name] = group_trials(filename, ("chunk_kib", "range_every", "pattern"),
                                      product(sizes, (0, 10), ties), trials, layouts)
    with (PAPER / "figures/replay-data.tex").open("w") as output:
        print("% Generated by prepare_replay_data.py from recorded profiles and paired trials.", file=output)
        observed_tables(output, observed)
        depth_tables(output, observed)
        synthetic_tables(output)


if __name__ == "__main__":
    main()
