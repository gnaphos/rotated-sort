"""Profile capture-order Tardis trades and extract a matched Redis replay window."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from math import isfinite
from pathlib import Path

from packed_trace_profile import profile


def read_trades(path):
    rows = []
    instruments = set()
    with gzip.open(path, "rt", newline="") as source:
        for row in csv.DictReader(source):
            event, receipt, price = int(row["timestamp"]), int(row["local_timestamp"]), float(row["price"])
            if rows and receipt < rows[-1][1]:
                raise ValueError("collector timestamps must follow capture order")
            if not isfinite(price):
                raise ValueError("trade prices must be finite")
            instruments.add((row["exchange"], row["symbol"]))
            rows.append((event, receipt, price))
    if len(instruments) != 1:
        raise ValueError("the source must contain trades for one exchange and symbol")
    return rows, instruments.pop()


def receipt_time(microseconds):
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=microseconds)).isoformat()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Tardis trades CSV (gzip compressed)")
    parser.add_argument("--kib", type=int, choices=(4, 64, 256), default=256)
    parser.add_argument("--start", type=int, default=0, help="zero-based first row in the replay window")
    parser.add_argument("--prefill", type=int, default=32768)
    parser.add_argument("--writes", type=int, default=16384)
    parser.add_argument("--trace", type=Path, help="where to write the projected replay CSV")
    args = parser.parse_args()
    if args.start < 0 or args.prefill < 0 or args.writes <= 0:
        parser.error("start and prefill must be nonnegative and writes must be positive")

    rows, (exchange, symbol) = read_trades(args.source)
    digest = hashlib.sha256()
    with args.source.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    report = {
        "exchange": exchange, "symbol": symbol, "source_sha256": digest.hexdigest(), "chunk_kib": args.kib,
        "first_receipt_utc": receipt_time(rows[0][1]), "last_receipt_utc": receipt_time(rows[-1][1]),
        "day": profile(rows, 0, args.kib * 64),
    }
    if args.trace:
        stop = args.start + args.prefill + args.writes
        if stop > len(rows):
            parser.error(f"requested rows through {stop} but the source contains {len(rows)}")
        window = rows[args.start:stop]
        report["window"] = {
            "start_row": args.start, "prefill": args.prefill, "first_receipt_utc": receipt_time(window[0][1]),
            "timed_start_utc": receipt_time(window[args.prefill][1]), "last_receipt_utc": receipt_time(window[-1][1]),
            **profile(window, args.prefill, args.kib * 64),
        }
        with args.trace.open("w", newline="") as output:
            writer = csv.writer(output, lineterminator="\n")
            writer.writerow(("event_time_us", "arrival_time_us", "value"))
            writer.writerows(window)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
