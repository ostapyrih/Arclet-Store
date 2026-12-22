"""Keep the last few catalog revisions online.

GitHub Pages lets caches hold index.json for ten minutes. A console with that older
index still asks for its revision, so those signed files must outlive the publication
that replaces them.
"""
import json
from pathlib import Path
import re
import tarfile

KEEP = 6
KEPT = "v1/kept.json"  # newest first; for the next publication only, consoles never read it
REVISION = re.compile(r"[0-9a-f]{64}")


def urls(value, base):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return {u for item in value for u in urls(item, base)}
    return {value[len(base):]} if isinstance(value, str) and value.startswith(base) else set()


def keep(site, archive, base):
    """Copy earlier revisions, and the files they name, from the last Pages artifact."""
    current = json.loads((site / "v1/index.json").read_bytes())["revision"]
    kept = []
    if archive:
        with tarfile.open(archive) as tar:
            files = {m.name.removeprefix("./"): m for m in tar.getmembers() if m.isfile()}
            read = lambda name: tar.extractfile(files[name]).read()
            order = [json.loads(read("v1/index.json"))["revision"]]
            if KEPT in files:
                order += json.loads(read(KEPT))
            kept = [r for r in dict.fromkeys(order) if REVISION.fullmatch(r) and r != current][:KEEP]
            wanted = {name for name in files if name.split("/")[0] == "v1" and name.split("/")[1] in kept}
            for name in [n for n in wanted if n.endswith(".json")]:
                wanted |= urls(json.loads(read(name)), base) & files.keys()
            for name in wanted:
                path = site / name
                if ".." in Path(name).parts or path.exists():
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(read(name))
    (site / KEPT).write_text(json.dumps(kept))
    return kept
