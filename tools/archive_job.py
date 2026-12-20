"""Entry point executed only from the reusable workflow's immutable checkout."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

import publish
from archived_source import NETWORK_ORIGIN, SourceError, source_bytes, source_reference


REGISTRY_FILES = ("reviewed-releases.json", "reviewed-listings.json")
MAX_EVENT = 128 << 10
MAX_REGISTRY = 8 << 20


def checked_json(path, limit):
    with path.open("rb") as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise SourceError("workflow JSON exceeds its size bound")
    value = json.loads(data)
    if not isinstance(value, dict):
        raise SourceError("invalid workflow JSON")
    return value


def dispatch_event(path):
    payload = checked_json(path, MAX_EVENT)
    fields = payload.get("inputs")
    if not isinstance(fields, dict) or fields.get("restore_legacy_icons") not in (None, "", False, "false"):
        raise SourceError("archive workflow requires an original Developer Console build dispatch")
    release = fields.get("release")
    if not isinstance(release, str) or not release:
        raise SourceError("approved release snapshot missing from original dispatch")
    reviewed = json.loads(release)
    source_reference(reviewed)
    if reviewed.get("kind") == "listing":
        raise SourceError("a listing review cannot retrieve an archived package")
    size = fields.get("archived_source_bytes")
    source_bytes(size)
    return release, size


def copy_registries(state, destination):
    for name in REGISTRY_FILES:
        path = state / name
        try:
            st = path.lstat()
        except FileNotFoundError:
            raise SourceError("protected main review registry is missing") from None
        if not stat.S_ISREG(st.st_mode):
            raise SourceError("protected main review registry is not a regular file")
        data = checked_json(path, MAX_REGISTRY)
        (destination / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                        encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--arclet", required=True)
    parser.add_argument("--builds", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--published-base")
    args = parser.parse_args()
    root = Path(publish.HERE)
    try:
        # GITHUB_EVENT_PATH is supplied by the runner. No workflow_call input
        # may change these bytes or appoint a build origin.
        review, size = dispatch_event(Path(os.environ["GITHUB_EVENT_PATH"]))
        copy_registries(args.state, root)
    except (OSError, KeyError, ValueError):
        parser.error("invalid original dispatch or protected-main review registry")
    os.environ.update(REVIEWED_RELEASE=review, ARCLET_STORE_ARCHIVED_SOURCE_BYTES=size,
                      ARCLET_STORE_SOURCE_ORIGIN=NETWORK_ORIGIN)
    sys.argv = ["publish.py", "--archive-game-only", "--arclet", args.arclet,
                "--builds", args.builds, "--key", args.key, "--cert", args.cert, "--out", args.out]
    if args.published_base:
        sys.argv += ["--published-base", args.published_base]
    publish.main()


if __name__ == "__main__":
    main()
