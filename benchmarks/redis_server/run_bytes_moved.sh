#!/bin/sh
set -eu

benchmark_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
build_dir=$(mktemp -d "${TMPDIR:-/tmp}/rls-bytes-moved.XXXXXXXX")
trap 'rm -rf "$build_dir"' EXIT

for layout in packed rotated slotted; do
    set --
    case "$layout" in
        packed) set -- -DRLS_BENCH_PACKED ;;
        slotted) set -- -DRLS_BENCH_SLOTTED ;;
    esac
    "${CXX:-c++}" -std=gnu++20 -O3 -Wall -Wextra -DRLS_BENCH_DIAGNOSTICS "$@" \
        -I"$benchmark_dir/../.." "$benchmark_dir/bytes_moved_experiment.cpp" \
        "$benchmark_dir/rotated_bench_data.cpp" -o "$build_dir/$layout"
    "$build_dir/$layout" > "$build_dir/$layout.csv"
done

awk 'NR == 1 || FNR > 1' "$build_dir/packed.csv" "$build_dir/rotated.csv" "$build_dir/slotted.csv"
