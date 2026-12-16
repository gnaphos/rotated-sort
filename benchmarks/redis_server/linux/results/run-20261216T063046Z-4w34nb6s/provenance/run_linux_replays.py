#!/usr/bin/env python3
"""Run the prescribed 54-row Linux replay using the verified existing build.

The upstream projection and benchmark scripts run unchanged. This wrapper
validates inputs and builds, records provenance, and packages actual results.
Python 3.9+ on Linux; standard library only. Run without sudo or python -O.
"""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import traceback
import zipfile

from capture_environment import collect_environment
import summarize_linux_results as summary

KIT = Path(__file__).resolve().parent
CODE_COMMIT = "0dcfe6556e6e26b5e7a175f4f8d7d54af8c72519"
REDIS_COMMIT = "3399357e7c17b668289386b8a15a3037bc4527b1"
TS_COMMIT = "66f6f219913c1fdc6a6669ca839ea06313fb9ba1"
LAYOUTS = ("packed", "rotated", "slotted")
SEEDS = (91, 271, 991, 2311, 5783, 7481)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def git_output(directory, *arguments):
    result = subprocess.run(["git", "-C", str(directory), *arguments],
                            capture_output=True, text=True, check=False)
    require(result.returncode == 0,
            f"Git check failed in {directory}: {result.stderr.strip()}")
    return result.stdout.strip()


def check_build(build):
    require(platform.system() == "Linux" and platform.machine() == "x86_64",
            "This run is the planned Linux/x86-64 validation.")
    require(os.geteuid() != 0, "Run as your ordinary account, without sudo.")
    require(__debug__, "Use ordinary python3; -O disables upstream assertions.")
    require(len(os.sched_getaffinity(0)) >= 2,
            "Allow at least two CPUs; do not pin the client and Redis together to one CPU.")
    for directory, expected in (("rotated-sort", CODE_COMMIT),
                                ("redis-core", REDIS_COMMIT),
                                ("redis-timeseries-8", TS_COMMIT)):
        actual = git_output(build / directory, "rev-parse", "HEAD")
        require(actual == expected, f"Unexpected revision in {directory}: {actual}")
    repository = build / "rotated-sort"
    changes = git_output(repository, "diff", "HEAD", "--", "benchmarks/redis_server")
    require(not changes, "The benchmark source has local edits. Review these before timing.")
    verification = json.loads((build / "verification.json").read_text())
    manifest = json.loads((build / "build-manifest.json").read_text())
    checks = verification.get("checks", [])
    require(verification.get("status") == "pass" and len(checks) == 4,
            "The expected four successful module checks are missing.")
    require(all(item.get("status") == "pass" for item in checks),
            "A recorded module correctness check did not pass.")
    stock = [item for item in checks if item.get("build") == "stock"]
    matched = {item.get("layout"): item for item in checks
               if item.get("build") == "timing"}
    require(len(stock) == 1 and set(matched) == set(LAYOUTS),
            "Verification must cover stock and the three timing modules.")
    require(set(stock[0].get("encodings_checked", [])) == {"UNCOMPRESSED", "COMPRESSED"},
            "The stock compressed/uncompressed verification record is incomplete.")
    hashes = {}
    paths = {"redis-core/src/redis-server": manifest["sha256"]["redis-core/src/redis-server"],
             "timeseries-stock.so": stock[0]["module_sha256"]}
    paths.update({f"modules/timing/timeseries-replay-{layout}.so": matched[layout]["module_sha256"]
                  for layout in LAYOUTS})
    for name, expected in paths.items():
        actual = digest(build / name)
        require(actual == expected, f"Binary changed since verification: {name}")
        hashes[name] = actual
    require(os.access(build / "redis-core/src/redis-server", os.X_OK),
            "The Redis server is not executable.")
    from zoneinfo import ZoneInfo
    ZoneInfo("America/New_York")
    return hashes


class Tee:
    def __init__(self, console, log):
        self.console, self.log = console, log

    def write(self, text):
        self.log.write(text)
        self.console.write(text)
        return len(text)

    def flush(self):
        self.log.flush()
        self.console.flush()


def run_upstream(script, arguments, output, error_log):
    """Run unchanged code in this process so termination unwinds server cleanup."""
    old_arguments, old_path = sys.argv, sys.path[:]
    sys.argv = [str(script), *map(str, arguments)]
    sys.path.insert(0, str(script.parent))
    try:
        with output.open("x") as stream, error_log.open("x") as log:
            with redirect_stdout(stream), redirect_stderr(Tee(sys.stderr, log)):
                runpy.run_path(str(script), run_name="__main__")
    finally:
        sys.argv = old_arguments
        sys.path[:] = old_path


def stop_cleanly(signum, _frame):
    # Unlike abrupt SIGTERM, this unwinds the upstream benchmark_server context.
    raise SystemExit(128 + signum)


def project_inputs(bench, result, manifest):
    lock = json.loads((KIT / "inputs.lock.json").read_text())
    require(lock["source_commit"] == CODE_COMMIT, "Input lock belongs to another code revision.")
    require({item["dataset"] for item in lock["inputs"]} == {"ocean-ii", "citi-bike"},
            "Expected exactly the Ocean II and Citi Bike inputs.")
    traces = {}
    for item in lock["inputs"]:
        name, source, projection = item["dataset"], item["source"], item["projection"]
        raw = KIT / "inputs/raw" / source["file"]
        require(raw.stat().st_size == source["bytes"] and digest(raw) == source["sha256"],
                f"Raw input hash/size mismatch: {raw.name}")
        output = result / "inputs" / projection["file"]
        arguments = [argument.replace("{source}", str(raw)).replace("{output}", str(output))
                     for argument in projection["arguments"]]
        script = bench / projection["script"]
        print(f"Preparing and checking {name} input...", flush=True)
        run_upstream(script, arguments, result / "logs" / f"{name}-projection.json",
                     result / "logs" / f"{name}-projection.stderr.log")
        require(output.stat().st_size == projection["bytes"] and digest(output) == projection["sha256"],
                f"Projected input hash/size mismatch for {name}; timing has not started.")
        traces[name] = output
        manifest["projections"].append({"dataset": name, "source_url": source["url"],
                                        "raw_sha256": source["sha256"],
                                        "trace_sha256": projection["sha256"],
                                        "script": str(script), "arguments": arguments,
                                        "records": projection["records"],
                                        "prefill": projection["prefill"]})
    return traces


def private_work_root(base, label, build):
    root = base / label
    executable = root / "redis-core/src/redis-server"
    executable.parent.mkdir(parents=True)
    executable.symlink_to(build / "redis-core/src/redis-server")
    return root


def zip_results(result, status):
    suffix = "complete" if status == "complete" else "incomplete"
    destination = result.with_name(f"{result.name}-{suffix}.zip")
    require(not destination.exists(), f"Result archive already exists: {destination}")
    partial = destination.with_name(destination.name + ".partial")
    with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(result.rglob("*")):
            if path.is_file():
                archive.write(path, Path(result.name) / path.relative_to(result))
    partial.rename(destination)
    return destination


def run(args):
    require(os.geteuid() != 0, "Run as your ordinary account, without sudo.")
    build = args.build_root.expanduser().resolve(strict=True)
    # Prevent overlapping kit runs against this same build; no system lock or sudo.
    with (build / ".linux-replay.lock").open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another replay kit is running against this build.") from None
        hashes = check_build(build)
        return run_locked(build, hashes)


def run_locked(build, hashes):
    output_parent = build / "linux-results"
    output_parent.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    result = Path(tempfile.mkdtemp(prefix=f"run-{stamp}-", dir=output_parent))
    for name in ("inputs", "logs", "provenance"):
        (result / name).mkdir()
    # A short private path avoids the Unix-socket pathname limit.
    temporary = Path(tempfile.mkdtemp(prefix="rlsrun-", dir="/tmp"))
    bench = build / "rotated-sort/benchmarks/redis_server"
    manifest = {
        "status": "preparing", "started_at_utc": utc_now(), "source_commit": CODE_COMMIT,
        "build_root": str(build), "private_server_root": str(temporary),
        "validated_binary_sha256": hashes,
        "benchmark_source_sha256": {p.name: digest(p) for p in sorted(bench.glob("*.py"))},
        "kit_sha256": {p.name: digest(p) for p in sorted(KIT.iterdir()) if p.is_file()},
        "protocol": {"chunk_kib": 256, "layouts": [f"{x}-batched" for x in LAYOUTS],
                     "trials_per_layout_case": 6, "seeds": list(SEEDS), "expected_rows": 54,
                     "receipt_ties": "event-ascending", "range_width_ms": 120000,
                     "prefill": {"ocean-ii": 32758, "citi-bike": 32768},
                     "range_every": {"ocean-ii": [0], "citi-bike": [0, 10]},
                     "series_per_case": 2, "cpu_affinity_policy": "inherited; wrapper does not pin CPUs",
                     "persistence": "RDB saves and AOF disabled by upstream harness",
                     "transport": "private local Unix socket; no TCP listener",
                     "arrival_replay": "arrival order only; no original interarrival sleeps",
                     "repetitions": "same recorded write trace; seeds vary query windows and case/layout order",
                     "server_lifetime": "fresh per layout/trial; Citi Bike cases share the process with deletion/prefill between cases",
                     "timed_interval": "client command replay; prefill and correctness checks are outside timing"},
        "projections": [], "timing_invocations": [],
    }
    write_json(result / "run-manifest.json", manifest)
    print(f"Result directory: {result}", flush=True)
    print("Running serially with the existing CPU allocation. Keep the server otherwise quiet.", flush=True)
    status, exit_code = "failed", 1
    report = None
    try:
        for name in ("build-manifest.json", "verification.json"):
            shutil.copyfile(build / name, result / "provenance" / name)
        for name in ("run_linux_replays.py", "capture_environment.py", "summarize_linux_results.py",
                     "inputs.lock.json", "README.md"):
            shutil.copyfile(KIT / name, result / "provenance" / name)
        traces = project_inputs(bench, result, manifest)
        write_json(result / "environment-before.json", collect_environment(build, "before"))
        manifest["status"] = "running"
        write_json(result / "run-manifest.json", manifest)
        cases = (("ocean-ii", 32758, (0,), "ocean-ii-linux-trials.csv"),
                 ("citi-bike", 32768, (0, 10), "citibike-linux-trials.csv"))
        for name, prefill, reads, csv_name in cases:
            root = private_work_root(temporary, name, build)
            arguments = [str(root), str(build / "modules/timing"),
                         "--trace", str(traces[name]), "--trace-prefill", str(prefill),
                         "--receipt-ties", "event-ascending", "--trace-range-ms", "120000",
                         "--chunks", "256", "--range-every", *map(str, reads),
                         "--trials", "6", "--layouts", *[f"{x}-batched" for x in LAYOUTS]]
            invocation = {"dataset": name, "started_at_utc": utc_now(),
                          "script": str(bench / "compare_backfill_patterns.py"),
                          "arguments": arguments, "result_csv": csv_name}
            manifest["timing_invocations"].append(invocation)
            write_json(result / "run-manifest.json", manifest)
            print(f"\nTiming {name}: six paired trials for each requested case...", flush=True)
            run_upstream(bench / "compare_backfill_patterns.py", arguments,
                         result / csv_name, result / "logs" / f"{name}-progress.log")
            invocation["finished_at_utc"] = utc_now()
            invocation["status"] = "completed"
            write_json(result / "run-manifest.json", manifest)
        paths = {"ocean-ii": result / "ocean-ii-linux-trials.csv",
                 "citi-bike": result / "citibike-linux-trials.csv"}
        rows, sources = summary.read_trials(paths)
        report = summary.summarize(rows, sources)
        # Recheck binary integrity after timing before marking this run complete.
        for name, expected in hashes.items():
            require(digest(build / name) == expected, f"Binary changed during timing: {name}")
        write_json(result / "linux-summary.json", report)
        (result / "linux-summary.md").write_text(summary.markdown(report))
        status, exit_code = "complete", 0
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            status, exit_code = "interrupted", 130
        elif isinstance(exc, SystemExit):
            status, exit_code = "interrupted", int(exc.code or 1)
        manifest["error"] = f"{type(exc).__name__}: {exc}"
        (result / "logs/failure.log").write_text(traceback.format_exc())
        print(f"\nRun stopped: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    finally:
        try:
            write_json(result / "environment-after.json", collect_environment(build, "after"))
        except Exception as exc:
            manifest["environment_after_error"] = str(exc)
        for log in temporary.glob("*/server/*.log"):
            shutil.copyfile(log, result / "logs" / f"redis-{log.parent.parent.name}-{log.name}")
        manifest["status"] = status
        manifest["exit_code"] = exit_code
        manifest["finished_at_utc"] = utc_now()
        manifest["result_file_sha256"] = {
            str(p.relative_to(result)): digest(p)
            for p in sorted(result.rglob("*")) if p.is_file() and p.name != "run-manifest.json"}
        write_json(result / "run-manifest.json", manifest)
        checksum_lines = [f"{digest(p)}  {p.relative_to(result)}"
                          for p in sorted(result.rglob("*")) if p.is_file()]
        (result / "SHA256SUMS").write_text("\n".join(checksum_lines) + "\n")
        try:
            archive = zip_results(result, status)
        finally:
            if status == "complete":
                shutil.rmtree(temporary)
    if status == "complete":
        print("\nLINUX REPLAYS COMPLETE: 54 measured rows, six paired trials per case.")
        for case in report["cases"]:
            pair = next(p for p in case["comparisons"]
                        if p["candidate"] == "rotated-batched" and p["baseline"] == "packed-batched")
            mode = "writes" if case["range_every"] == 0 else "mixed"
            values = pair["end_to_end"]
            print(f"{case['label']} {mode}: rotation/packed median paired gain "
                  f"{values['median_gain_percent']:+.1f}% "
                  f"({values['wins']} wins, {values['ties']} ties, {values['losses']} losses)")
        print(f"Full summary: {result / 'linux-summary.md'}")
    else:
        print("INCOMPLETE RUN: preserve the logs; no completed benchmark claim is made.")
    print(f"RESULT ZIP: {archive}", flush=True)
    return exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-root", type=Path, default=Path.home() / "rls-linux")
    args = parser.parse_args()
    os.umask(0o077)
    sys.dont_write_bytecode = True
    signal.signal(signal.SIGTERM, stop_cleanly)
    signal.signal(signal.SIGHUP, stop_cleanly)
    try:
        return run(args)
    except Exception as exc:
        print(f"Preparation stopped: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
