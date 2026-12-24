#!/usr/bin/env python3
"""Collect hardware, software and resource-limit metadata for a Linux run.

Exclude hostnames, accounts, network details and environment-variable dumps.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _error(exc):
    return {"error": type(exc).__name__, "errno": getattr(exc, "errno", None)}


def _read(path):
    try:
        return Path(path).read_text().strip()
    except (OSError, UnicodeError) as exc:
        return _error(exc)


def _run(args, first_line=False):
    try:
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, timeout=5, env={**os.environ, "LC_ALL": "C"})
        output = proc.stdout.strip()
        if first_line:
            output = output.splitlines()[0] if output else ""
        return {"exit_code": proc.returncode, "output": output}
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
        return _error(exc)


def _cgroup_path(value):
    value = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or "\x00" in value:
        raise ValueError("invalid cgroup path")
    return path


def _cpu_cgroups():
    """Read CPU/cpuset limits from visible cgroup ancestors, omitting group paths."""
    membership, mountinfo = _read("/proc/self/cgroup"), _read("/proc/self/mountinfo")
    result = {"scope": "current group through visible mount root; higher limits may be hidden",
              "hierarchies": []}
    if not isinstance(membership, str) or not isinstance(mountinfo, str):
        result.update(status="unavailable", membership_error=membership if isinstance(membership, dict) else None,
                      mountinfo_error=mountinfo if isinstance(mountinfo, dict) else None)
        return result
    mounts = []
    for line in mountinfo.splitlines():
        try:
            left, right = line.split(" - ", 1)
            info, kind = left.split(), right.split()
            if kind[0] in {"cgroup", "cgroup2"}:
                mounts.append((kind[0], _cgroup_path(info[3]), _cgroup_path(info[4]), set(kind[2].split(","))))
        except (ValueError, IndexError):
            continue
    for line in membership.splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        wanted = set(parts[1].split(",")) & {"cpu", "cpuset"}
        version = 2 if parts[0] == "0" and not parts[1] else 1
        if version == 1 and not wanted:
            continue
        entry = {"version": version, "controllers": ["cpu", "cpuset"] if version == 2 else sorted(wanted)}
        result["hierarchies"].append(entry)
        try:
            group = _cgroup_path(parts[2])
        except ValueError:
            entry["status"] = "unavailable: unsafe or namespace-relative membership"
            continue
        resolved = None
        for kind, mount_root, mountpoint, options in sorted(mounts, key=lambda item: len(item[1].parts)):
            if kind != ("cgroup2" if version == 2 else "cgroup") or (version == 1 and not wanted <= options):
                continue
            try:
                relative = group.relative_to(mount_root)
                base = mountpoint.resolve(strict=True)
                current = (base / relative).resolve(strict=True)
                current.relative_to(base)
                if current.is_dir():
                    resolved = current, base
                    break
            except (OSError, ValueError, RuntimeError):
                continue
        if resolved is None:
            entry["status"] = "unavailable: current group cannot be resolved within a visible mount"
            continue
        current, base = resolved
        fields = ["cpu.max", "cpu.stat", "cpuset.cpus.effective"] if version == 2 else (
            (["cpu.cfs_quota_us", "cpu.cfs_period_us", "cpu.stat"] if "cpu" in wanted else []) +
            (["cpuset.cpus", "cpuset.effective_cpus"] if "cpuset" in wanted else []))
        entry.update(status="resolved", levels=[])
        while True:
            entry["levels"].append({"depth": len(entry["levels"]), **{key: _read(current / key) for key in fields}})
            if current == base:
                break
            current = current.parent
    result["status"] = "inspected" if result["hierarchies"] else "unavailable: no CPU/cpuset membership found"
    return result


def collect_environment(build_root, label):
    """Capture system context without changing settings or running workloads.

    Command errors record their status and type; stderr and executable paths
    are omitted. CPU/stat counters describe the system, not individual cases.
    """
    root = Path(build_root)
    data = {"schema_version": 1, "label": label, "capture_started_utc": _utc()}
    data["os"] = {"system": platform.system(), "release": platform.release(),
                  "machine": platform.machine(), "distribution": {}}
    release = _read("/etc/os-release")
    if isinstance(release, str):
        for line in release.splitlines():
            key, sep, value = line.partition("=")
            if sep and key in {"ID", "ID_LIKE", "VERSION_ID", "VERSION_CODENAME", "PRETTY_NAME"}:
                data["os"]["distribution"][key] = value.strip('"')
    else:
        data["os"]["distribution"] = release
    data["cpu"] = {"logical_count": os.cpu_count(), "cpuinfo": []}
    try:
        data["cpu"]["allowed_affinity"] = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError) as exc:
        data["cpu"]["allowed_affinity"] = _error(exc)
    cpuinfo = _read("/proc/cpuinfo")
    fields = {"processor", "vendor_id", "model name", "cpu family", "model", "stepping",
              "microcode", "physical id", "core id", "cpu cores", "siblings", "cpu MHz",
              "cache size", "cache_alignment", "address sizes", "flags"}
    if isinstance(cpuinfo, str):
        for block in cpuinfo.split("\n\n"):
            row = {}
            for line in block.splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip() in fields:
                    row[key.strip()] = value.strip()
            if row:
                data["cpu"]["cpuinfo"].append(row)
    else:
        data["cpu"]["cpuinfo"] = cpuinfo
    data["cpu_cgroups"] = _cpu_cgroups()
    data["numa_nodes"] = {p.name: {key: _read(p / key) for key in ("cpulist", "distance")}
                          for p in sorted(Path("/sys/devices/system/node").glob("node[0-9]*"))}
    data["virtualization"] = _run(["systemd-detect-virt"])
    policy_fields = ("scaling_driver", "scaling_governor", "affected_cpus", "related_cpus",
                     "cpuinfo_min_freq", "cpuinfo_max_freq", "cpuinfo_cur_freq",
                     "scaling_min_freq", "scaling_max_freq", "scaling_cur_freq",
                     "energy_performance_preference")
    policy_root = Path("/sys/devices/system/cpu/cpufreq")
    data["cpufreq"] = {"frequency_unit": "kHz", "policies": {
        p.name: {key: _read(p / key) for key in policy_fields}
        for p in sorted(policy_root.glob("policy[0-9]*"))}}
    if not data["cpufreq"]["policies"]:
        data["cpufreq"]["status"] = "no policies exposed"
    controls = ("intel_pstate/no_turbo", "intel_pstate/status", "cpufreq/boost",
                "amd_pstate/status", "smt/active", "online", "isolated", "nohz_full")
    data["cpu_controls"] = {p: _read(Path("/sys/devices/system/cpu") / p) for p in controls}
    data["software"] = {"python_version": platform.python_version(),
                        "python_implementation": platform.python_implementation(),
                        "libc": list(platform.libc_ver())}
    commands = {name: [name, "--version"] for name in ("gcc", "g++", "make", "cmake", "git", "ldd")}
    commands.update({"openssl": ["openssl", "version"],
                     "redis": [str(root / "redis-core/src/redis-server"), "--version"]})
    data["software"].update({key: _run(cmd, first_line=True) for key, cmd in commands.items()})
    packages = ["libc6", "libstdc++6", "libgcc-s1", "libssl-dev", "libssl3t64", "zlib1g"]
    data["software"]["packages"] = _run(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${Architecture}\n", *packages])
    artifacts = ["redis-core/src/redis-server", "timeseries-stock.so"] + [
        f"modules/timing/timeseries-replay-{layout}.so" for layout in ("packed", "rotated", "slotted")]
    data["artifacts"] = {}
    for name in artifacts:
        try:
            path = root / name
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            data["artifacts"][name] = {"sha256": digest.hexdigest(), "size_bytes": path.stat().st_size}
        except OSError as exc:
            data["artifacts"][name] = _error(exc)
    data["system_snapshot_utc"] = _utc()
    data["memory_bytes"] = {}
    memory = _read("/proc/meminfo")
    if isinstance(memory, str):
        for line in memory.splitlines():
            key, _, value = line.partition(":")
            if key in {"MemTotal", "MemFree", "MemAvailable", "Buffers", "Cached", "SwapTotal", "SwapFree"}:
                data["memory_bytes"][key] = int(value.split()[0]) * 1024
    else:
        data["memory_bytes"] = memory
    try:
        data["load_average_1_5_15_minutes"] = list(os.getloadavg())
    except OSError as exc:
        data["load_average_1_5_15_minutes"] = _error(exc)
    stat = _read("/proc/stat")
    data["proc_stat"] = {} if isinstance(stat, str) else stat
    ticks = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal", "guest", "guest_nice")
    for line in stat.splitlines() if isinstance(stat, str) else []:
        key, *values = line.split()
        if key == "cpu" or (key.startswith("cpu") and key[3:].isdigit()):
            data["proc_stat"][key] = dict(zip(ticks, map(int, values)))
        elif key in {"ctxt", "processes", "procs_running", "procs_blocked"}:
            data["proc_stat"][key] = int(values[0])
    data["proc_stat_clock_ticks_per_second"] = os.sysconf("SC_CLK_TCK")
    data["capture_finished_utc"] = _utc()
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--label", choices=("before", "after"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(collect_environment(args.build_root, args.label), indent=2) + "\n")
