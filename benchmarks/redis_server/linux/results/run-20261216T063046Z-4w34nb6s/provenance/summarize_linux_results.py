#!/usr/bin/env python3
"""Summarize the complete 54-row targeted replay run, using paired trial ratios.

Python 3.9+, standard library only. This validates the recorded CSV protocol;
it does not establish that the files came from a particular machine or OS.
Incomplete runs are rejected, and no output report is written on validation failure.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import median, quantiles
import sys

SEEDS = (91, 271, 991, 2311, 5783, 7481)
LAYOUTS = ("packed-batched", "rotated-batched", "slotted-batched")
LABELS = dict(zip(LAYOUTS, ("Packed", "Rotated", "Slotted")))
DATASETS = {
    "ocean-ii": {"label": "Ocean II", "modes": (0,), "writes_per_series": 32778, "late_per_series": 32033},
    "citi-bike": {"label": "Citi Bike", "modes": (0, 10), "writes_per_series": 32768, "late_per_series": 25680},
}
NUMERIC = (
    "late_lag_p50", "late_lag_p95", "max_late_run", "actual_late_pct", "commands_per_second",
    "add_server_us", "range_server_us", "add_p99_us", "range_p99_us", "series_bytes",
    "server_us_per_write_including_reads", "chunks_per_series", "buffer_growths", "chunk_splits",
)
INTEGERS = ("trial", "seed", "chunk_kib", "range_every")
REQUIRED = set(INTEGERS + NUMERIC + ("late_pct", "pattern", "lag_band", "layout"))
EXPECTED_KEYS = {(dataset, every, layout, trial)
                 for dataset, info in DATASETS.items() for every in info["modes"]
                 for layout in LAYOUTS for trial in range(1, 7)}


def read_trials(paths):
    """Read complete, uniquely paired data; return rows and source-file provenance."""
    rows, sources, profiles = {}, [], {}
    for dataset, path in paths.items():
        raw = path.read_bytes()
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)) or not REQUIRED <= set(fields):
            raise ValueError(f"{path.name}: missing or duplicated header columns; missing {sorted(REQUIRED - set(fields))}")
        count = 0
        for row in reader:
            where = f"{path.name}:{reader.line_num}"
            if None in row or any(row.get(field) in (None, "") for field in REQUIRED):
                raise ValueError(f"{where}: malformed or incomplete CSV row")
            try:
                for field in INTEGERS:
                    row[field] = int(row[field])
                for field in NUMERIC:
                    row[field] = float(row[field])
            except ValueError as exc:
                raise ValueError(f"{where}: invalid numeric value") from exc
            if any(not math.isfinite(row[field]) or row[field] < 0 for field in NUMERIC):
                raise ValueError(f"{where}: numeric metrics must be finite and nonnegative")
            if any(row[field] <= 0 for field in ("commands_per_second", "server_us_per_write_including_reads", "series_bytes", "chunks_per_series")):
                raise ValueError(f"{where}: throughput, total server cost, memory, and chunk count must be positive")
            for field in ("max_late_run", "series_bytes", "chunks_per_series", "buffer_growths", "chunk_splits"):
                if not row[field].is_integer():
                    raise ValueError(f"{where}: {field} must be an integer count")
            if (row["chunk_kib"] != 256 or row["pattern"] != "trace-event-ascending"
                    or row["late_pct"] != "observed" or row["lag_band"] != "observed"):
                raise ValueError(f"{where}: expected the 256 KiB observed, event-ascending replay")
            trial = row["trial"]
            if trial not in range(1, 7) or row["seed"] != SEEDS[trial - 1]:
                raise ValueError(f"{where}: expected trials 1–6 paired with seeds {SEEDS}")
            key = (dataset, row["range_every"], row["layout"], trial)
            if key not in EXPECTED_KEYS:
                raise ValueError(f"{where}: unexpected workload/layout/trial {key}")
            if key in rows:
                raise ValueError(f"{where}: duplicate workload/layout/trial {key}")
            info = DATASETS[dataset]
            expected_late = 100 * info["late_per_series"] / info["writes_per_series"]
            if not math.isclose(row["actual_late_pct"], expected_late, rel_tol=0, abs_tol=1e-8):
                raise ValueError(f"{where}: late fraction does not match the pinned {info['label']} input")
            profile = tuple(row[field] for field in ("late_lag_p50", "late_lag_p95", "max_late_run", "actual_late_pct"))
            if profiles.setdefault(dataset, profile) != profile:
                raise ValueError(f"{where}: arrival profile changed across paired layouts/trials")
            if row["range_every"] == 0 and (row["range_server_us"] or row["range_p99_us"]):
                raise ValueError(f"{where}: write-only case contains nonzero range timing")
            rows[key] = row
            count += 1
        sources.append({"dataset": dataset, "file": path.name, "sha256": hashlib.sha256(raw).hexdigest(), "rows": count})
    missing = EXPECTED_KEYS - rows.keys()
    if missing:
        examples = "; ".join(str(key) for key in sorted(missing)[:6])
        raise ValueError(f"incomplete run: received {len(rows)}/54 rows; missing {len(missing)} ({examples}). No summary produced")
    return rows, sources


def paired_summary(candidate, baseline, field, lower_is_better=False):
    """Keep every paired ratio. Quartiles use linear interpolation (inclusive)."""
    ratios = [(base[field] / item[field] if lower_is_better else item[field] / base[field])
              for item, base in zip(candidate, baseline)]
    gains = [100 * (ratio - 1) for ratio in ratios]
    q1, _, q3 = quantiles(gains, n=4, method="inclusive")
    return {
        "metric": field, "lower_is_better": lower_is_better, "paired_trials": 6,
        "median_gain_percent": median(gains), "q1_gain_percent": q1, "q3_gain_percent": q3,
        "minimum_gain_percent": min(gains), "maximum_gain_percent": max(gains),
        "wins": sum(ratio > 1 for ratio in ratios), "ties": sum(ratio == 1 for ratio in ratios),
        "losses": sum(ratio < 1 for ratio in ratios),
        "pairs": [{"trial": trial, "seed": SEEDS[trial - 1], "candidate": item[field], "baseline": base[field],
                   "speed_ratio": ratio, "gain_percent": gain}
                  for trial, (item, base, ratio, gain) in enumerate(zip(candidate, baseline, ratios, gains), 1)],
    }


def summarize(rows, sources):
    cases = []
    for dataset, info in DATASETS.items():
        for every in info["modes"]:
            writes = 2 * info["writes_per_series"]
            reads = 0 if every == 0 else 2 * ((info["writes_per_series"] + every - 1) // every)
            layouts = {layout: [rows[dataset, every, layout, trial] for trial in range(1, 7)] for layout in LAYOUTS}
            summaries = []
            for layout, trials in layouts.items():
                values = {field: median(row[field] for row in trials) for field in NUMERIC}
                values["end_to_end_writes_per_second"] = median(row["commands_per_second"] * writes / (writes + reads) for row in trials)
                summaries.append({"layout": layout, "trials": 6, "medians": values})
            pairs = []
            for candidate, baseline in ((LAYOUTS[1], LAYOUTS[0]), (LAYOUTS[2], LAYOUTS[0]), (LAYOUTS[2], LAYOUTS[1])):
                pairs.append({
                    "candidate": candidate, "baseline": baseline,
                    "end_to_end": paired_summary(layouts[candidate], layouts[baseline], "commands_per_second"),
                    "server_execution": paired_summary(layouts[candidate], layouts[baseline], "server_us_per_write_including_reads", True),
                })
            cases.append({"dataset": dataset, "label": info["label"], "chunk_kib": 256, "range_every": every,
                          "expected_counts_from_protocol": {"writes": writes, "ranges": reads, "commands": writes + reads},
                          "layout_summaries": summaries, "comparisons": pairs})
    return {"status": "complete", "validated_rows": 54, "trials_per_layout_case": 6, "seeds": list(SEEDS),
            "validation_scope": "CSV protocol, row completeness, input late fractions, and trial pairing; host identity and benchmark execution are not verified by this tool",
            "method": {"gain": "median of six within-trial speed ratios minus one, expressed as a percentage",
                       "server_speed_ratio": "baseline total server microseconds per write / candidate total server microseconds per write, including scheduled reads",
                       "quartiles": "inclusive linear interpolation of the six paired percentage gains",
                       "memory": "TS.INFO per-series allocation estimate; not process RSS",
                       "uncertainty": "quartiles, range, and win counts are descriptive; no confidence interval or significance claim"},
            "sources": sources, "cases": cases}


def markdown(report):
    lines = ["# Targeted Linux replay summary", "", "**Complete CSV run: 54 rows; six paired trials per layout and case.**",
             "Host identity and benchmark execution must be checked against the run's environment record. This tool checks CSV completeness and pairing.",
             "", "## Absolute rates and costs", "",
             "Entries are medians of six trial measurements. End-to-end command throughput includes scheduled reads; the writes/s column converts it using the prescribed command counts.",
             "", "| Case | Layout | Thousand commands/s | Thousand writes/s | Server µs/write including reads | Add µs | Range µs | TS.INFO KiB/series |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for case in report["cases"]:
        label = case["label"] + (" writes" if case["range_every"] == 0 else " mixed (R10)")
        for summary in case["layout_summaries"]:
            values = summary["medians"]
            range_us = "—" if case["range_every"] == 0 else f"{values['range_server_us']:.3f}"
            lines.append(f"| {label} | {LABELS[summary['layout']]} | {values['commands_per_second']/1000:.1f} | {values['end_to_end_writes_per_second']/1000:.1f} | {values['server_us_per_write_including_reads']:.3f} | {values['add_server_us']:.3f} | {range_us} | {values['series_bytes']/1024:.1f} |")
    lines += ["", "TS.INFO values are allocation estimates for one series, not process RSS. The add and range columns summarize each trial's mean server time per call.",
              "", "## Paired speed gains", "", "Each gain is calculated within a trial before taking the median. Positive values favour the candidate. Server gains invert total server cost per write, including reads. These are not ratios of the displayed median rates.",
              "", "| Case | Candidate / baseline | Median end-to-end gain | Paired IQR | Paired range | Wins / ties / losses | Median server gain |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for case in report["cases"]:
        label = case["label"] + (" writes" if case["range_every"] == 0 else " mixed (R10)")
        for pair in case["comparisons"]:
            e, s = pair["end_to_end"], pair["server_execution"]
            lines.append(f"| {label} | {LABELS[pair['candidate']]} / {LABELS[pair['baseline']]} | {e['median_gain_percent']:+.1f}% | {e['q1_gain_percent']:+.1f}% to {e['q3_gain_percent']:+.1f}% | {e['minimum_gain_percent']:+.1f}% to {e['maximum_gain_percent']:+.1f}% | {e['wins']} / {e['ties']} / {e['losses']} | {s['median_gain_percent']:+.1f}% |")
    lines += ["", "IQRs use inclusive linear interpolation. Six paired gains, their range, and win counts describe these repeats; they are not confidence intervals or a significance test. JSON output retains every pair for both metrics.",
              "", "## Expected workload counts", "", "Counts below follow the pinned protocol; the CSV does not independently record call counts. The benchmark driver checks actual call counts and final contents before emitting a result row.",
              "", "| Case | Writes across two series | Range calls | Total commands |", "|---|---:|---:|---:|"]
    for case in report["cases"]:
        label = case["label"] + (" writes" if case["range_every"] == 0 else " mixed (R10)")
        c = case["expected_counts_from_protocol"]
        lines.append(f"| {label} | {c['writes']:,} | {c['ranges']:,} | {c['commands']:,} |")
    lines += ["", "## Input result files", ""]
    for source in report["sources"]:
        lines.append(f"- `{source['file']}`: {source['rows']} rows; SHA-256 `{source['sha256']}`.")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocean-ii", type=Path, required=True, help="18-row Ocean II write-only timing CSV")
    parser.add_argument("--citi-bike", type=Path, required=True, help="36-row Citi Bike write-only and mixed timing CSV")
    parser.add_argument("--json-out", type=Path, help="write machine-readable summary including all paired ratios")
    parser.add_argument("--markdown-out", type=Path, help="write readable summary instead of standard output")
    args = parser.parse_args(argv)
    paths = {"ocean-ii": args.ocean_ii, "citi-bike": args.citi_bike}
    try:
        destinations = [path.resolve() for path in (args.json_out, args.markdown_out) if path is not None]
        if len(set(destinations)) != len(destinations) or set(destinations) & {path.resolve() for path in paths.values()}:
            raise ValueError("report destinations must be distinct and must not overwrite an input CSV")
        rows, sources = read_trials(paths)
        report = summarize(rows, sources)
        rendered = markdown(report)
        if args.json_out:
            args.json_out.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
        if args.markdown_out:
            args.markdown_out.write_text(rendered)
        else:
            print(rendered, end="")
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        parser.exit(2, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
