"""Replay completed Citi Bike trips using end time as an arrival proxy."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from packed_trace_profile import profile


LOCAL_ZONE = ZoneInfo("America/New_York")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def unix_us(value):
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        # Older archives include fractional seconds with a variable number of digits.
        stamp = datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f")
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=LOCAL_ZONE)
    delta = stamp - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def read_trips(path):
    with ZipFile(path) as archive:
        for entry in sorted(archive.namelist()):
            parts = PurePosixPath(entry).parts
            if not entry.lower().endswith(".csv") or any(part.startswith((".", "__MACOSX")) for part in parts):
                continue
            with archive.open(entry) as source:
                reader = csv.DictReader(io.TextIOWrapper(source, encoding="utf-8-sig", newline=""))
                if {"started_at", "ended_at"} <= set(reader.fieldnames or ()):
                    start, end = "started_at", "ended_at"
                elif {"starttime", "stoptime"} <= set(reader.fieldnames or ()):
                    start, end = "starttime", "stoptime"
                else:
                    raise ValueError(f"unrecognized Citi Bike header in {entry}")
                for row in reader:
                    yield unix_us(row[start]), unix_us(row[end])


def utc(microseconds):
    return (EPOCH + timedelta(microseconds=microseconds)).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help="where to write the projected trace CSV")
    parser.add_argument("sources", type=Path, nargs="+", help="Citi Bike ZIP downloads")
    parser.add_argument("--records", type=int, default=65536)
    parser.add_argument("--prefill", type=int, default=32768)
    args = parser.parse_args()
    if not 0 < args.prefill < args.records:
        parser.error("prefill must be positive and smaller than the requested window")

    source_info, rows = [], []
    invalid = 0
    for path in sorted(args.sources):
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        source_info.append({"file": path.name, "sha256": digest.hexdigest()})
        for start, end in read_trips(path):
            if end <= start:
                invalid += 1
                continue
            rows.append((start, end, (end - start) / 1_000_000))
    rows.sort(key=lambda row: (row[1], row[0]))
    if len(rows) < args.records:
        parser.error(f"requested {args.records} valid trips but found {len(rows)}")
    window = rows[:args.records]

    with args.trace.open("w", newline="") as destination:
        writer = csv.writer(destination, lineterminator="\n")
        writer.writerow(("event_time_us", "arrival_time_us", "value"))
        writer.writerows(window)
    print(json.dumps({
        "sources": source_info, "valid_in_archive": len(rows), "nonpositive_duration": invalid,
        "records": len(window), "prefill": args.prefill,
        "first_completion_utc": utc(window[0][1]), "last_completion_utc": utc(window[-1][1]),
        "timed_start_utc": utc(window[args.prefill][1]),
        "packed_64_kib": profile(window, args.prefill, 64 * 64),
        "packed_256_kib": profile(window, args.prefill, 256 * 64),
    }, indent=2))


if __name__ == "__main__":
    main()
