#!/usr/bin/env python3
"""Offline, single-use staging only. Never called by CI or the publisher."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

OLD_REVIEWED_COMMIT = "e3a67e8873dec902906fe65f0794bf111f489e07"

OLD_VERIFIER = r"""
import json
from pathlib import Path
import sys
archive, site, expected, store_tools, os_tools, root_path = sys.argv[1:]
sys.path[:0] = [store_tools, os_tools]
import catalog_v2, ed25519, listing_reviews, published_baseline
site = Path(site)
root = bytes.fromhex(Path(root_path).read_text().split()[0])
listing_reviews.extract_site(archive, site)
# Only explicitly selected v2 can seed this one-off migration. No old v1 fallback.
catalog = catalog_v2.read(site, root, ed25519.verify)
index = json.loads((site / "v2/index.json").read_bytes())
if index["revision"] != expected:
    raise ValueError("the signed staging source is not the selected last revision")
if published_baseline.read_site(site, root, ed25519.verify) != catalog:
    raise ValueError("the detached old projection does not match the reviewed v2 revision")
listing_reviews.package_integrity(catalog, site)
print(json.dumps(catalog))
"""

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("old-store", "new-store", "arclet", "source", "out", "key", "cert"):
        p.add_argument("--"+name, required=True, type=Path)
    p.add_argument("--revision", required=True)
    a = p.parse_args()
    if not re.fullmatch(r"[a-f0-9]{64}", a.revision):
        p.error("--revision must be the full verified last catalog digest")
    if a.out.exists() or not a.out.parent.is_dir():
        p.error("--out must be a new directory under an existing directory")
    commit = subprocess.check_output(["git","-C",str(a.old_store),"rev-parse","HEAD"],text=True).strip()
    if commit != OLD_REVIEWED_COMMIT or subprocess.check_output(
        ["git","-C",str(a.old_store),"status","--porcelain"],text=True
    ).strip():
        p.error("--old-store must be a clean checkout of the reviewed pre-cutover commit " + OLD_REVIEWED_COMMIT)
    root_path = a.arclet / "keys/project.pub"
    os_tools = str((a.arclet / "os/tools").resolve())
    sys.path[:0] = [str((a.new_store / "tools").resolve()), os_tools]
    import arcrelease, catalog_v1, ed25519, listing_reviews, published_baseline
    root = bytes.fromhex(root_path.read_text().split()[0])
    with tempfile.TemporaryDirectory(prefix=".canonical-v1-", dir=a.out.parent) as temp:
        site = Path(temp) / "site"
        catalog = json.loads(subprocess.check_output([
            sys.executable, "-B", "-c", OLD_VERIFIER, str(a.source), str(site), a.revision,
            str((a.old_store / "tools").resolve()), os_tools, str(root_path),
        ]))
        packages = listing_reviews.package_integrity(catalog, site)
        # Work only in a freshly extracted staging copy, never on a live or old tree.
        shutil.rmtree(site / "v2")
        for name in ("catalog.json", "catalog.json.sig"):
            (site / name).unlink(missing_ok=True)
        catalog_v1.write(site, catalog, a.key, a.cert.read_bytes(), arcrelease.sign)
        actual = published_baseline.read_site(site, root, ed25519.verify)
        if actual != catalog or listing_reviews.package_integrity(actual, site) != packages:
            raise ValueError("the new signed seed changed a catalog record or listed package")
        catalog_v1.check_pages_budget(site)
        site.rename(a.out)
    print(json.loads((a.out / "v1/index.json").read_bytes())["revision"])

if __name__ == "__main__":
    main()
