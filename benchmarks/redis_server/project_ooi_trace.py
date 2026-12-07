"""Extract the OOI glider's recorded observation time, ingestion time, and depth."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from math import isfinite
from pathlib import Path
import re

from packed_trace_profile import profile


NTP_EPOCH_OFFSET = 2_208_988_800


def read_ooidap(path):
    raw = path.read_bytes()
    fields = {}
    parts = re.split(r"^(ingestion_timestamp|time|depth)\[(\d+)\]\s*$", raw.decode("ascii"), flags=re.M)
    for field, length, data in zip(parts[1::3], parts[2::3], parts[3::3]):
        values = [float(value) for value in data.strip().split(",")]
        if len(values) != int(length) or not all(isfinite(value) for value in values):
            raise ValueError(f"invalid {field} array")
        fields[field] = values
    if set(fields) != {"time", "ingestion_timestamp", "depth"} or len({len(v) for v in fields.values()}) != 1:
        raise ValueError("expected OPeNDAP ASCII arrays of time, ingestion_timestamp, and depth")

    def unix_us(ntp_seconds):
        if ntp_seconds < NTP_EPOCH_OFFSET:
            raise ValueError("missing or invalid ocean timestamp")
        return round((ntp_seconds - NTP_EPOCH_OFFSET) * 1_000_000)

    rows = [(unix_us(event), unix_us(receipt), depth)
            for event, receipt, depth in zip(fields["time"], fields["ingestion_timestamp"], fields["depth"])]
    return rows, hashlib.sha256(raw).hexdigest()


def utc(microseconds):
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=microseconds)).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="OOI OPeNDAP ASCII response")
    parser.add_argument("trace", type=Path, help="where to write the Redis trace CSV")
    parser.add_argument("--prefill", type=int, default=32768)
    args = parser.parse_args()
    rows, digest = read_ooidap(args.source)
    ordered = sorted(rows, key=lambda row: (row[1], row[0]))
    if not 0 < args.prefill < len(rows) or ordered[args.prefill - 1][1] == ordered[args.prefill][1]:
        parser.error("prefill must end at a receipt-time boundary within the trace")

    with args.trace.open("w", newline="") as destination:
        writer = csv.writer(destination, lineterminator="\n")
        writer.writerow(("event_time_us", "arrival_time_us", "value"))
        writer.writerows(rows)
    print(json.dumps({
        "source_sha256": digest, "records": len(rows), "prefill": args.prefill,
        "first_observation_utc": utc(min(row[0] for row in rows)),
        "last_observation_utc": utc(max(row[0] for row in rows)),
        "first_ingested_utc": utc(ordered[0][1]), "last_ingested_utc": utc(ordered[-1][1]),
        "file_order_resolves_ties_by_event": ordered == sorted(rows, key=lambda row: row[1]),
        "packed_64_kib": profile(ordered, args.prefill, 64 * 64),
        "packed_256_kib": profile(ordered, args.prefill, 256 * 64),
    }, indent=2))


if __name__ == "__main__":
    main()
