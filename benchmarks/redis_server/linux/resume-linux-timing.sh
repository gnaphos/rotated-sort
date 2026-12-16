#!/usr/bin/env bash
# Resume the pinned build after the stock TimeSeries Python/pip check failed.
# The existing native check and Redis core build are reused.
# Dependencies must be installed before building; timing runs are separate.
set -Eeuo pipefail
umask 077

RLS_ROOT=$(realpath -m -- "${1:-$HOME/rls-linux}")
RLS_JOBS=${RLS_BUILD_JOBS:-4}
RLS_CODE_COMMIT=0dcfe6556e6e26b5e7a175f4f8d7d54af8c72519
RLS_REDIS_COMMIT=3399357e7c17b668289386b8a15a3037bc4527b1
RLS_TS_COMMIT=66f6f219913c1fdc6a6669ca839ea06313fb9ba1

if [[ $(id -u) -eq 0 ]]; then
    printf 'Run the build as a non-root user.\n' >&2
    exit 1
fi
if [[ ! -d "$RLS_ROOT" ]]; then
    printf 'Existing build directory not found: %s\n' "$RLS_ROOT" >&2
    exit 1
fi
if [[ "$RLS_ROOT" =~ [[:space:]] ]] || [[ ! "$RLS_JOBS" =~ ^[1-9][0-9]*$ ]]; then
    printf 'Use a directory without whitespace and a positive RLS_BUILD_JOBS value.\n' >&2
    exit 1
fi
if [[ $(uname -m) != x86_64 ]]; then
    printf 'Linux/x86-64 is required for this build.\n' >&2
    exit 1
fi
python3 - "$RLS_ROOT" <<'PY'
import os, sys
if len(os.fsencode(sys.argv[1] + '/server/bench.sock')) > 100:
    raise SystemExit('Choose a shorter build path for the private Redis Unix socket.')
PY

mkdir -p "$RLS_ROOT/logs" "$RLS_ROOT/modules/timing"
RLS_LOG_DIR=$(mktemp -d "$RLS_ROOT/logs/resume.XXXXXX")
printf 'Build directory: %s\n' "$RLS_ROOT"
printf 'Compiler jobs: %s\n' "$RLS_JOBS"

rls_run() {
    local rls_step=$1
    shift
    printf '\n%s\n' "$rls_step"
    if ( set -e; "$@" ) >"$RLS_LOG_DIR/$rls_step.log" 2>&1; then
        printf '  completed\n'
    else
        printf '  failed; last log lines follow:\n' >&2
        tail -n 45 "$RLS_LOG_DIR/$rls_step.log" >&2
        printf '\nFull log: %s/%s.log\n' "$RLS_LOG_DIR" "$rls_step" >&2
        return 1
    fi
}

rls_check_commit() {
    local rls_actual
    rls_actual=$(git -C "$1" rev-parse HEAD)
    if [[ "$rls_actual" != "$2" ]]; then
        printf 'Source revision mismatch in %s: %s\n' "$1" "$rls_actual" >&2
        return 1
    fi
}

# Resume requires the three pinned checkouts, a built Redis server, and
# an unpatched TimeSeries checkout at the stock-build stage.
rls_check_commit "$RLS_ROOT/rotated-sort" "$RLS_CODE_COMMIT"
rls_check_commit "$RLS_ROOT/redis-core" "$RLS_REDIS_COMMIT"
rls_check_commit "$RLS_ROOT/redis-timeseries-8" "$RLS_TS_COMMIT"

RLS_BENCH="$RLS_ROOT/rotated-sort/benchmarks/redis_server"
RLS_TS="$RLS_ROOT/redis-timeseries-8"
rls_check_commit "$RLS_TS/deps/readies" af9223083273333e3f6f1ab65a9279a10410d3c3

if [[ ! -x "$RLS_ROOT/redis-core/src/redis-server" ]]; then
    printf 'The completed Redis server executable is missing.\n' >&2
    exit 1
fi
if [[ -e "$RLS_ROOT/timeseries-stock.so" ]]; then
    printf 'Stock module already exists; the build has passed this resume stage.\n' >&2
    exit 1
fi
if ! git -C "$RLS_TS" diff --quiet HEAD -- Makefile src; then
    printf 'TimeSeries source has already been modified; this resume script expects the unpatched stock-build stage.\n' >&2
    exit 1
fi

# Readies calls a missing pip module a missing Python interpreter. Verify both
# explicitly, then select that same interpreter using its documented override.
RLS_PYTHON=$(command -v python3)
if ! "$RLS_PYTHON" -m pip --version; then
    printf '\nInstall the missing build prerequisite, then rerun this resume script:\nsudo apt-get install -y --no-install-recommends python3-pip\n' >&2
    exit 1
fi
export MYPY="$RLS_PYTHON"
rls_run python-build-check env CHECK=1 VERBOSE=0 "$RLS_TS/deps/readies/bin/getpy3"

rls_run timeseries-stock-build make -C "$RLS_TS" -j"$RLS_JOBS" CC=gcc CXX=g++ NPROC="$RLS_JOBS" DEBUG= PROFILE= COV= SAN= VG= SHOW=1 build

RLS_MODULE=$(python3 - "$RLS_TS" <<'PY'
from pathlib import Path
import sys
paths = list((Path(sys.argv[1]) / 'bin').rglob('redistimeseries.so'))
if len(paths) != 1:
    raise SystemExit('Expected exactly one freshly built TimeSeries module, found: ' + repr(paths))
print(paths[0].resolve())
PY
)
cp "$RLS_MODULE" "$RLS_ROOT/timeseries-stock.so"

rls_run patch-experimental-check git -C "$RLS_TS" apply --check "$RLS_BENCH/redis-experimental.patch"
rls_run patch-experimental git -C "$RLS_TS" apply "$RLS_BENCH/redis-experimental.patch"
rls_run patch-replay-check git -C "$RLS_TS" apply --check "$RLS_BENCH/redis-replay-metrics.patch"
rls_run patch-replay git -C "$RLS_TS" apply "$RLS_BENCH/redis-replay-metrics.patch"
cp "$RLS_BENCH/rotated_bench_chunk.c" "$RLS_TS/src/rotated_bench_chunk.c"

# Rebuild module C objects after applying the patches.
rls_run timeseries-clean-objects make -C "$RLS_TS" CC=gcc CXX=g++ DEBUG= PROFILE= COV= SAN= VG= ALL=0 DEPS=0 clean

for RLS_LAYOUT in packed rotated slotted; do
    RLS_LAYOUT_FLAGS=()
    case "$RLS_LAYOUT" in
        packed) RLS_LAYOUT_FLAGS=(-DRLS_BENCH_PACKED) ;;
        slotted) RLS_LAYOUT_FLAGS=(-DRLS_BENCH_SLOTTED) ;;
    esac
    rls_run "bridge-$RLS_LAYOUT" g++ -std=gnu++20 -O3 -DNDEBUG -fPIC \
        -I"$RLS_ROOT/rotated-sort" "${RLS_LAYOUT_FLAGS[@]}" \
        -c "$RLS_BENCH/rotated_bench_data.cpp" -o "$RLS_TS/rotated_bench_data.o"
    rls_run "module-$RLS_LAYOUT" make -C "$RLS_TS" -j"$RLS_JOBS" \
        CC=gcc CXX=g++ NPROC="$RLS_JOBS" DEBUG= PROFILE= COV= SAN= VG= SHOW=1 build
    cp "$RLS_MODULE" "$RLS_ROOT/modules/timing/timeseries-replay-$RLS_LAYOUT.so"
done

cat >"$RLS_ROOT/verify-linux-build.py" <<'RLS_VERIFY_PY'
"""Verify pinned Redis module behavior and instrumentation.

Each check uses a short private directory outside the source checkout and
retains Redis logs on success or failure. These are correctness checks;
timing measurements are collected by the replay runner.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import signal
import struct
import sys
import tempfile


def terminate_cleanly(signum, frame):
    # Unwind benchmark_server's context so Redis cleanup runs.
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bench-source", type=Path, required=True)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--timing-modules", type=Path, required=True)
    parser.add_argument("--diagnostic-modules", type=Path)
    parser.add_argument("--fixed-scratch-modules", type=Path)
    parser.add_argument("--stock-module", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("do not use python -O: repository correctness checks use assertions")
    if struct.calcsize("P") != 8:
        parser.error("these capacity fingerprints are for the requested 64-bit build")

    source = args.bench_source.resolve()
    executable = (args.build_root / "redis-core/src/redis-server").resolve(strict=True)
    sys.path.insert(0, str(source))
    from compare_backfill_patterns import KEYS, pack_replay
    from compare_redis_server import (
        benchmark_server, info_map, load_series, replay_counters, series_info, verify,
    )

    signal.signal(signal.SIGTERM, terminate_cleanly)
    signal.signal(signal.SIGHUP, terminate_cleanly)
    run_root = Path(tempfile.mkdtemp(prefix="rlscheck-", dir="/tmp"))
    print(f"Private verification roots and Redis logs: {run_root}", file=sys.stderr, flush=True)

    def private_root(label):
        root = run_root / label
        destination = root / "redis-core/src/redis-server"
        destination.parent.mkdir(parents=True)
        destination.symlink_to(executable)
        return root

    def counters(client):
        raw = info_map(client.cmd("INFO", "timeseries_chunk_replay"))
        return {key.removeprefix("timeseries_"): int(value)
                for key, value in raw.items() if key.startswith("timeseries_")}

    def delta(client, before):
        after = counters(client)
        return {key: after[key] - value for key, value in before.items()}

    def sample_counts(client, key):
        raw = client.cmd("TS.INFO", key, "DEBUG")
        chunks = dict(zip(raw[::2], raw[1::2]))[b"Chunks"]
        return [dict(zip(chunk[::2], chunk[1::2]))[b"samples"] for chunk in chunks]

    capacities = {"packed": 256, "rotated": 245, "slotted": 227}
    initial = [(i * 1000, i / 4) for i in range(1, 301)]
    arrivals = [(5, -1.25), (6, -1.5)]
    expected = sorted(initial + arrivals)
    _, params = pack_replay(initial, arrivals, range_every=0, seed=91)
    _, _, _, commands, write_count = params
    results = []

    if args.stock_module is not None:
        module = args.stock_module.resolve(strict=True)
        with benchmark_server(private_root("stock"), "stock", module) as (client, _):
            verify(client)
            verify(client, "COMPRESSED")
            assert "buffer_growths" not in counters(client), "stock module has replay patch"
        results.append({"build": "stock", "status": "pass",
                        "encodings_checked": ["UNCOMPRESSED", "COMPRESSED"],
                        "module_sha256": sha256(module.read_bytes()).hexdigest()})

    builds = [("timing", args.timing_modules),
              ("instrumented", args.diagnostic_modules),
              ("fixed-scratch", args.fixed_scratch_modules)]
    for build, directory in builds:
        if directory is None:
            continue
        instrumented = build != "timing"
        for layout, capacity in capacities.items():
            module = (directory / f"timeseries-replay-{layout}.so").resolve(strict=True)
            # The "rotated" selector activates the adapter for all three layouts.
            # The module's compile-time flags determine its storage layout.
            with benchmark_server(private_root(f"{build}-{layout}"), "rotated", module) as (client, _):
                before = replay_counters(client)
                verify(client)
                after = replay_counters(client)
                assert all(end > start for start, end in zip(before, after)), \
                    "verification did not exercise adapter growth and splitting"
                assert ("insert_count" in counters(client)) == instrumented, \
                    "diagnostic flags do not match requested build kind"

                load_series(client, initial, 4096, KEYS)
                for key in KEYS:
                    info = series_info(client, key)
                    assert (info[b"chunkType"], info[b"chunkSize"], info[b"totalSamples"]) == \
                        (b"uncompressed", 4096, 300)
                    assert sample_counts(client, key) == [capacity, 300 - capacity], \
                        f"wrong layout/capacity for {build}/{layout}"

                before = counters(client)
                client.run(commands)
                changes = delta(client, before)
                # Two late writes per full first chunk use one batched reserve.
                assert changes["buffer_growths"] == len(KEYS)
                assert changes["chunk_splits"] == 0
                if instrumented:
                    assert changes["insert_count"] == write_count
                    assert changes["historical_insert_count"] == write_count
                    assert changes["depth_sum"] == capacity * write_count
                    assert sum(changes[f"depth_bin_{i}"] for i in range(9)) == write_count
                    if layout == "packed":
                        assert changes["insert_record_bytes"] == 16 * changes["depth_sum"]
                        assert changes["insert_slot_bytes"] == 0
                    elif layout == "slotted":
                        assert changes["insert_record_bytes"] == 0
                        assert changes["insert_slot_bytes"] == 2 * changes["depth_sum"]
                    else:
                        assert changes["insert_record_bytes"] > 0
                        assert changes["insert_slot_bytes"] == 0

                # Isolate one full forward range before any other verification reads.
                before_read = counters(client)
                actual = [(ts, float(value)) for ts, value in
                          client.cmd("TS.RANGE", KEYS[0], "-", "+")]
                assert actual == expected
                read_changes = delta(client, before_read)
                requested_bytes = None
                if instrumented:
                    requested_bytes = 16 * (24576 if build == "fixed-scratch" else capacity + 2)
                    assert read_changes["range_chunks"] == 2
                    assert read_changes["range_rows"] == len(expected)
                    assert read_changes["range_scratch_grows"] == 1
                    assert read_changes["range_scratch_requested_bytes"] == requested_bytes, \
                        "range instrumentation/fixed-scratch object flags are incorrect"
                for key in KEYS:
                    actual = [(ts, float(value)) for ts, value in client.cmd("TS.RANGE", key, "-", "+")]
                    assert actual == expected
                    reverse = [(ts, float(value)) for ts, value in client.cmd("TS.REVRANGE", key, "-", "+")]
                    assert reverse == list(reversed(expected))

            results.append({"build": build, "layout": layout, "status": "pass",
                            "module_sha256": sha256(module.read_bytes()).hexdigest(),
                            "initial_chunk_samples": [capacity, 300 - capacity],
                            "late_writes": write_count, "buffer_growths": len(KEYS),
                            "chunk_splits": 0, "range_scratch_requested_bytes": requested_bytes})

    json.dump({"status": "pass", "private_run_root": str(run_root), "checks": results},
              sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
RLS_VERIFY_PY

rls_verify_modules() {
    python3 "$RLS_ROOT/verify-linux-build.py" \
        --bench-source "$RLS_BENCH" \
        --build-root "$RLS_ROOT" \
        --timing-modules "$RLS_ROOT/modules/timing" \
        --stock-module "$RLS_ROOT/timeseries-stock.so" \
        >"$RLS_ROOT/verification.json"
}

# Record toolchain versions and binary hashes. Compiler commands are in logs/.
python3 - "$RLS_ROOT" "$RLS_JOBS" "$RLS_LOG_DIR" <<'RLS_MANIFEST_PY'
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys

root = Path(sys.argv[1])

def command(args, cwd=None):
    try:
        p = subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, check=False)
        return {"returncode": p.returncode, "output": p.stdout.strip()}
    except OSError as exc:
        return {"error": str(exc)}

def file_text(path):
    try:
        return Path(path).read_text()
    except OSError as exc:
        return str(exc)

sources = {}
for label, relative in [("research", "rotated-sort"), ("redis", "redis-core"),
                        ("timeseries", "redis-timeseries-8")]:
    directory = root / relative
    sources[label] = {
        "commit": command(["git", "rev-parse", "HEAD"], directory),
        "status": command(["git", "status", "--short"], directory),
    }
sources["timeseries"]["submodules"] = command(
    ["git", "submodule", "status", "--recursive"], root / "redis-timeseries-8")

files = [root / "redis-core/src/redis-server", root / "timeseries-stock.so",
         root / "verify-linux-build.py",
         *sorted((root / "modules/timing").glob("*.so"))]
checksums = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in files}
report = {
    "built_at_utc": datetime.now(timezone.utc).isoformat(),
    "build_root": str(root),
    "platform": platform.platform(),
    "python": sys.version,
    "compiler_jobs": int(sys.argv[2]),
    "resume_build_logs": sys.argv[3],
    "bridge_flags": "-std=gnu++20 -O3 -DNDEBUG -fPIC",
    "layout_macros": {"packed": "RLS_BENCH_PACKED", "rotated": None,
                      "slotted": "RLS_BENCH_SLOTTED"},
    "patches": ["redis-experimental.patch", "redis-replay-metrics.patch"],
    "sources": sources,
    "sha256": checksums,
    "os_release": file_text("/etc/os-release"),
    "cpu": command(["lscpu"]),
    "memory": command(["free", "-h"]),
    "load": file_text("/proc/loadavg"),
    "tool_versions": {tool: command([tool, "--version"])
                      for tool in ("gcc", "g++", "make", "cmake", "git",
                                   "autoconf", "automake", "libtoolize")},
    "openssl": command(["pkg-config", "--modversion", "openssl"]),
    "pip": command([sys.executable, "-m", "pip", "--version"]),
    "redis_version": command([str(root / "redis-core/src/redis-server"), "--version"]),
    "timed_experiments_run": False,
}
(root / "build-manifest.json").write_text(json.dumps(report, indent=2) + "\n")
RLS_MANIFEST_PY

rls_run redis-correctness rls_verify_modules

python3 - "$RLS_ROOT" <<'RLS_SUMMARY_PY'
import json
from pathlib import Path
import sys
root = Path(sys.argv[1])
report = json.loads((root / "verification.json").read_text())
assert report["status"] == "pass"
assert len(report["checks"]) == 4
print("\nBUILD AND CORRECTNESS CHECKS PASSED")
print("Stock Redis TimeSeries (uncompressed and compressed): PASS")
for check in report["checks"]:
    if "layout" in check:
        print(f"{check['layout'].capitalize()} batched layout: PASS")
print(f"Build directory: {root}")
print(f"Verification report: {root / 'verification.json'}")
print(f"Build/environment record: {root / 'build-manifest.json'}")
print("Build verified; ready to run the replay benchmark.")
RLS_SUMMARY_PY
