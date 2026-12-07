"""Extract station, observation time, and receipt time from NOAA MADIS METAR files."""

import argparse
import csv
import gzip
from math import isfinite
from pathlib import Path
import struct
import sys
from typing import NamedTuple


TYPES = {1: "b", 2: "c", 3: "h", 4: "i", 5: "f", 6: "d"}
MADIS_FLOAT_FILL = 3.4028234663852886e38


class Variable(NamedTuple):
    dimensions: tuple[int, ...]
    format: str
    size: int
    offset: int


def metar_records(path, temperature=False):
    with gzip.open(path, "rb") as source:
        data = source.read()
    magic = data[:4]
    if magic not in (b"CDF\x01", b"CDF\x02"):
        raise ValueError(f"{path}: expected classic NetCDF (CDF-1 or CDF-2)")
    pos = 4

    def number(fmt="I"):
        nonlocal pos
        value = struct.unpack_from(">" + fmt, data, pos)[0]
        pos += struct.calcsize(">" + fmt)
        return value

    def padded(size):
        nonlocal pos
        start = pos
        pos += (size + 3) & ~3
        return data[start:start + size]

    def name():
        return padded(number()).decode("ascii")

    def entries(tag):
        actual, count = number(), number()
        if actual == 0 and count == 0:
            return range(0)
        if actual != tag:
            raise ValueError(f"{path}: invalid NetCDF header tag {actual}")
        return range(count)

    def skip_attributes():
        for _ in entries(12):
            name()
            fmt = TYPES[number()]
            padded(number() * struct.calcsize(">" + fmt))

    count = number()
    dimensions = []
    for _ in entries(10):
        name()
        dimensions.append(number())
    record_dim = dimensions.index(0)
    skip_attributes()
    variables = {}
    for _ in entries(11):
        field = name()
        shape = tuple(number() for _ in range(number()))
        skip_attributes()
        fmt = TYPES[number()]
        variables[field] = Variable(shape, fmt, number(), number("I" if magic[-1] == 1 else "Q"))

    # Classic NetCDF interleaves the variables that share the unlimited record dimension.
    record_size = sum(var.size for var in variables.values() if var.dimensions[:1] == (record_dim,))
    event, received, station = (variables[k] for k in ("timeObs", "timeReceived", "stationName"))
    if (event.dimensions != (record_dim,) or received.dimensions != (record_dim,)
            or station.dimensions[:1] != (record_dim,) or len(station.dimensions) != 2 or station.format != "c"):
        raise ValueError(f"{path}: unexpected MADIS field shapes")
    station_size = dimensions[station.dimensions[1]]
    air_temperature = variables["temperature"] if temperature else None
    if air_temperature is not None and air_temperature.dimensions != (record_dim,):
        raise ValueError(f"{path}: unexpected air temperature shape")
    for index in range(count):
        start = index * record_size
        observed_s = struct.unpack_from(">" + event.format, data, start + event.offset)[0]
        received_s = struct.unpack_from(">" + received.format, data, start + received.offset)[0]
        station_start = start + station.offset
        station_id = data[station_start:station_start + station_size].split(b"\0", 1)[0].strip().decode("ascii")
        if 946684800 <= observed_s < 4102444800 and 946684800 <= received_s < 4102444800:
            row = (round(1000 * observed_s), round(1000 * received_s), station_id)
            if air_temperature is not None:
                value = struct.unpack_from(">" + air_temperature.format, data, start + air_temperature.offset)[0]
                if value == MADIS_FLOAT_FILL or not isfinite(value):
                    continue
                row += (value,)
            yield row
        else:
            print(f"Skipping {path.name} record {index}: invalid timestamps", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+", help="NOAA MADIS METAR hourly .gz files")
    parser.add_argument("--temperature", action="store_true", help="include observed air temperatures, skipping fill values")
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    fields = ("event_time_ms", "arrival_time_ms", "station_id")
    writer.writerow(fields + ("value",) if args.temperature else fields)
    for path in sorted(args.paths):
        writer.writerows(metar_records(path, args.temperature))


if __name__ == "__main__":
    main()
