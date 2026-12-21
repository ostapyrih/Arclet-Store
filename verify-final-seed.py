#!/usr/bin/env python3
"""Verify the exact staged canonical seed before the final Pages deploy."""
import argparse
import json
from pathlib import Path
import sys

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--store", required=True, type=Path)
p.add_argument("--arclet", required=True, type=Path)
p.add_argument("--source", required=True, type=Path)
p.add_argument("--revision", required=True)
p.add_argument("--out", required=True, type=Path)
a = p.parse_args()
sys.path[:0] = [str((a.store / "tools").resolve()), str((a.arclet / "os/tools").resolve())]
import catalog_v1, ed25519, published_baseline

root = bytes.fromhex((a.arclet / "keys/project.pub").read_text().split()[0])
published_baseline.restore(a.source, a.out, root, ed25519.verify)
index = json.loads((a.out / "v1/index.json").read_bytes())
if index["revision"] != a.revision or index["schema"] != catalog_v1.SCHEMA or "max_game_package_bytes" in index:
    p.error("the artifact does not carry the exact final canonical revision")
print(index["revision"])
