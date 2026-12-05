"""Apply the experiment's changes to a clean RedisTimeSeries v8.10.0 checkout."""

import argparse
import difflib
import hashlib
import json
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()

    manifest = Path(__file__).with_name("redis-source-edits.json")
    changes = json.loads(manifest.read_text(encoding="utf-8"))
    patches = []
    for name, change in changes.items():
        original = (args.checkout / name).read_bytes()
        if hashlib.sha256(original).hexdigest() != change["sha256"]:
            parser.error(f"{name} differs from RedisTimeSeries v8.10.0; use a clean checkout")
        before = original.decode("utf-8").splitlines(keepends=True)
        after = before.copy()
        for offset, removed, added in reversed(change["edits"]):
            after[offset:offset + removed] = added
        patches.extend(difflib.unified_diff(before, after, fromfile=f"a/{name}", tofile=f"b/{name}"))

    subprocess.run(["git", "apply"], input="".join(patches), text=True, cwd=args.checkout, check=True)


if __name__ == "__main__":
    main()
