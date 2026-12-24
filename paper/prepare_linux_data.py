#!/usr/bin/env python3
"""Generate the manuscript's Linux table rows from all 54 original trial rows."""
import importlib.util
from pathlib import Path
import sys

# Avoid creating bytecode files in the archived results directory.
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent
RESULTS = (ROOT.parent / "benchmarks/redis_server/linux/results"
           / "run-20261216T063046Z-4w34nb6s")
module_spec = importlib.util.spec_from_file_location(
    "linux_summary", RESULTS / "provenance/summarize_linux_results.py")
summary = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(summary)
rows, sources = summary.read_trials({
    "ocean-ii": RESULTS / "ocean-ii-linux-trials.csv",
    "citi-bike": RESULTS / "citibike-linux-trials.csv",
})
report = summary.summarize(rows, sources)

headline, absolute, paired = [], [], []
labels = {"packed-batched": "Packed", "rotated-batched": "Rotated", "slotted-batched": "Slotted"}
for case in report["cases"]:
    label = case["label"] + (", writes" if case["range_every"] == 0 else ", mixed")
    layouts = {item["layout"]: item["medians"] for item in case["layout_summaries"]}
    comparisons = {(p["candidate"], p["baseline"]): p for p in case["comparisons"]}
    rotation = comparisons["rotated-batched", "packed-batched"]["end_to_end"]
    slotted = comparisons["slotted-batched", "packed-batched"]["end_to_end"]
    headline.append(f"{label} & {layouts['packed-batched']['commands_per_second']/1000:.1f} & "
                    f"{rotation['median_gain_percent']:+.1f}\\% & {slotted['median_gain_percent']:+.1f}\\% \\\\")
    for layout, values in layouts.items():
        absolute.append(f"{label} & {labels[layout]} & {values['commands_per_second']/1000:.1f} & "
                        f"{values['end_to_end_writes_per_second']/1000:.1f} & "
                        f"{values['server_us_per_write_including_reads']:.3f} & "
                        f"{values['series_bytes']/1024:.1f} \\\\")
    for pair in case["comparisons"]:
        e, server = pair["end_to_end"], pair["server_execution"]
        paired.append(f"{label} & {labels[pair['candidate']]} / {labels[pair['baseline']]} & "
                      f"{e['median_gain_percent']:+.1f}\\% & "
                      f"[{e['minimum_gain_percent']:+.1f}, {e['maximum_gain_percent']:+.1f}] & "
                      f"{e['wins']}/{e['ties']}/{e['losses']} & {server['median_gain_percent']:+.1f}\\% \\\\")

text = ["% Generated from all 54 Linux trial rows by prepare_linux_data.py.",
        "% Paired gains are medians of within-trial throughput ratios."]
for name, content in (("LinuxHeadline", headline), ("LinuxAbsoluteRows", absolute), ("LinuxPairedRows", paired)):
    text.append("\\newcommand{\\" + name + "}{%\n" + "\n".join(content) + "\n}")
(ROOT / "figures/linux-data.tex").write_text("\n".join(text) + "\n")
print("Generated figures/linux-data.tex from 54 measured rows; no trials removed.")
