#!/usr/bin/env python3
"""Offline staging of one catalog index during a coordinated DEV cutover."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

OLD_REVIEWED_COMMIT = "bd7c00ef57d004447d52bf9ceb10c1fa18c1ce9d"
OLD_VERIFIER = r"""
import json
from pathlib import Path
import sys
archive, target, revision, store_tools, os_tools, root_path = sys.argv[1:]
sys.path[:0] = [store_tools, os_tools]
import ed25519, published_baseline
root = bytes.fromhex(Path(root_path).read_text().split()[0])
site = Path(target)
catalog = published_baseline.restore(archive, site, root, ed25519.verify)
index = json.loads((site / "v1/index.json").read_bytes())
if index["revision"] != revision:
    raise ValueError("the reviewed source revision is not the selected one")
print(json.dumps(catalog))
"""


def non_catalog_files(site):
    files = {}
    for p in site.rglob("*"):
        if p.is_file() and p.relative_to(site).parts[0] != "v1":
            with p.open("rb") as stream:
                files[p.relative_to(site)] = hashlib.file_digest(stream, "sha512").hexdigest()
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("old-store", "new-store", "arclet", "source", "canonical-out", "bridge-out", "key", "cert"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{64}", args.revision):
        parser.error("--revision must be the full verified last catalog digest")
    if (args.canonical_out.exists() or args.bridge_out.exists()
            or args.canonical_out.parent.resolve() != args.bridge_out.parent.resolve()
            or args.canonical_out.resolve() == args.bridge_out.resolve()
            or not args.canonical_out.parent.is_dir()):
        parser.error("use two distinct new destinations under one existing directory")
    prev = ["git", "-C", str(args.old_store)]
    if (subprocess.check_output(prev + ["rev-parse","HEAD"],text=True).strip() != OLD_REVIEWED_COMMIT
            or subprocess.check_output(prev + ["status","--porcelain"],text=True).strip()):
        parser.error("--old-store must be a clean checkout of the reviewed previous publisher")
    os_tools = str((args.arclet / "os/tools").resolve())
    sys.path[:0] = [str((args.new_store / "tools").resolve()), os_tools]
    import arcrelease, catalog_v1, ed25519, listing_reviews, published_baseline
    key_path = args.arclet / "keys/project.pub"
    root = bytes.fromhex(key_path.read_text().split()[0])
    cert = args.cert.read_bytes()
    with tempfile.TemporaryDirectory(prefix=".store-index-transition-", dir=args.canonical_out.parent) as temp:
        site = Path(temp) / "canonical"
        catalog = json.loads(subprocess.check_output([
            sys.executable, "-B", "-c", OLD_VERIFIER, str(args.source), str(site), args.revision,
            str((args.old_store / "tools").resolve()), os_tools, str(key_path),
        ]))
        expected_files = non_catalog_files(site)
        packages = listing_reviews.package_integrity(catalog, site)
        catalog_v1.write(site, catalog, args.key, cert, arcrelease.sign)
        confirmed = published_baseline.read_site(site, root, ed25519.verify)
        if confirmed != catalog or listing_reviews.package_integrity(confirmed, site) != packages:
            raise ValueError("re-encoding changed a signed package or record")
        catalog_v1.check_pages_budget(site)
        if non_catalog_files(site) != expected_files:
            raise ValueError("re-encoding changed a non-catalog file")
        bridge = Path(temp) / "bridge"
        shutil.copytree(site, bridge, copy_function=os.link)
        path = bridge / "v1/index.json"
        signature_path = path.with_suffix(".json.sig")
        index = json.loads(path.read_bytes())
        if index["schema"] != catalog_v1.SCHEMA or "max_game_package_bytes" in index:
            raise ValueError("the final canonical index has incorrect schema")
        body = catalog_v1.wire(dict(index, max_game_package_bytes=134217728))
        signature = cert + arcrelease.sign(body, args.key)
        listing_reviews.verify_catalog(body, signature, root, ed25519.verify)
        path.unlink()
        signature_path.unlink()
        path.write_bytes(body)
        signature_path.write_bytes(signature)
        catalog_v1.check_pages_budget(bridge)
        if non_catalog_files(bridge) != expected_files:
            raise ValueError("bridge unexpectedly changed a non-catalog file")
        site.rename(args.canonical_out)
        bridge.rename(args.bridge_out)
    print(index["revision"], f"{len(catalog['games'])} records, {len(packages)} package files, {len(expected_files)} identical non-catalog files")

if __name__ == "__main__":
    main()
