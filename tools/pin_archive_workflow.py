"""Render publish.yml's immutable archive caller; this is never run by CI."""

import argparse
from pathlib import Path
import re
import subprocess
import sys


CALLEE = "ostapyrih/Arclet-Store/.github/workflows/publish-archived.yml"
FULL_SHA = re.compile(r"[a-f0-9]{40}")
ROOT = Path(__file__).resolve().parents[1]


def pinned_caller(text, revision):
    if not FULL_SHA.fullmatch(revision) or revision == "0" * 40:
        raise ValueError("pin a nonzero full commit SHA (not a branch, tag or abbreviated SHA)")
    # After first activation, update only the literal callee pin. The
    # other guarded caller/job/deploy settings must remain in place.
    pinned = re.compile(r"^    uses: " + re.escape(CALLEE) + r"@[a-f0-9]{40}$", re.MULTILINE)
    if matches := pinned.findall(text):
        legacy = text.partition("  build:\n")[2].partition("  archive:\n")[0]
        if (len(matches) != 1 or "id-token" in legacy or "inputs.archived_source_bytes == ''" not in legacy
                or text.count("  archive:\n") != 1 or "needs: [build, archive]" not in text):
            raise ValueError("unexpected activated publish.yml structure; review the migration manually")
        return pinned.sub(f"    uses: {CALLEE}@{revision}", text)
    raise ValueError("the reviewed archive workflow caller is not pinned")


def supported_pin(revision, repo):
    if not FULL_SHA.fullmatch(revision) or revision == "0"*40:
        raise ValueError("pin a nonzero full commit SHA")
    def show(file):
        return subprocess.check_output(["git", "-C", str(repo), "show", f"{revision}:{file}"],
                                       text=True, stderr=subprocess.DEVNULL)
    try:
        # Validate a real reviewed commit, not a fictional future pin.
        if subprocess.check_output(["git", "-C", str(repo), "cat-file", "-t", revision],
                                   text=True, stderr=subprocess.DEVNULL).strip() != "commit":
            raise ValueError("workflow pin is not a commit")
        for file in (".github/workflows/publish-archived.yml", "tools/archive_job.py", "tools/archived_source.py"):
            if not show(file):
                raise ValueError("the immutable archive publisher is incomplete at that commit")
        writer = show("tools/catalog_v1.py")
        if 'SCHEMA = "arclet-store-v1"' not in writer:
            raise ValueError("pin a publisher that emits the canonical v1 index")
    except subprocess.CalledProcessError:
        raise ValueError("the immutable publisher commit or its required files are not available") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--out", type=Path, help="preview destination; default stdout")
    args = parser.parse_args()
    try:
        supported_pin(args.revision, ROOT)
        result = pinned_caller((ROOT / ".github/workflows/publish.yml").read_text(), args.revision)
    except ValueError as exc:
        parser.error(str(exc))
    if args.out:
        args.out.write_text(result, encoding="utf-8")
    else:
        sys.stdout.write(result)


if __name__ == "__main__":
    main()
