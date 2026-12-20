"""Render publish.yml's immutable archive caller; this is never run by CI."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


CALLEE = "ostapyrih/Arclet-Store/.github/workflows/publish-archived.yml"
FULL_SHA = re.compile(r"[a-f0-9]{40}")
ROOT = Path(__file__).resolve().parents[1]


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("unexpected legacy publish.yml structure; review the migration manually")
    return text.replace(old, new, 1)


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
    # The normal builder loses its OIDC capability entirely. Only the
    # immutable reusable job can receive it. Direct archive mode never falls
    # back into a legacy rebuild.
    text = replace_once(text, """    if: github.ref == 'refs/heads/main'
    runs-on: ubuntu-latest
    permissions:
      contents: write
      actions: read
      id-token: write
""", """    if: github.ref == 'refs/heads/main' && (github.event_name != 'workflow_dispatch' || inputs.archived_source_bytes == '')
    runs-on: ubuntu-latest
    permissions:
      contents: write
      actions: read
""")
    for line in [
        "          ARCLET_STORE_ARCHIVED_SOURCE_BYTES: ${{ inputs.archived_source_bytes }}\n",
        "          ARCLET_STORE_SOURCE_ORIGIN: ${{ vars.ARCLET_STORE_SOURCE_ORIGIN }}\n",
    ]:
        if text.count(line) != 2:
            raise ValueError("unexpected legacy publish.yml archive environment")
        text = text.replace(line, "")
    start = text.index('          archived = os.environ["ARCLET_STORE_ARCHIVED_SOURCE_BYTES"]\n')
    end = text.index('          print("mode="', start)
    text = text[:start] + text[end:]
    return replace_once(text, """  deploy:
    needs: build
""", f"""  archive:
    if: github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch' && inputs.archived_source_bytes != ''
    uses: {CALLEE}@{revision}
    permissions:
      contents: write
      id-token: write
    secrets:
      ARCLET_BUILD_READ_KEY: ${{{{ secrets.ARCLET_BUILD_READ_KEY }}}}
      ARCLET_STORE_KEY: ${{{{ secrets.ARCLET_STORE_KEY }}}}
      ARCLET_STORE_CERT: ${{{{ secrets.ARCLET_STORE_CERT }}}}

  deploy:
    needs: [build, archive]
    if: >-
      always() &&
      ((needs.build.result == 'success' && needs.archive.result == 'skipped') ||
       (needs.build.result == 'skipped' && needs.archive.result == 'success'))
""")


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
        config = json.loads(show("store.json"))
        if config.get("catalog_v2") is not True or config.get("catalog_replay_revision") is not None:
            raise ValueError("enable catalog_v2 at the immutable publisher commit before creating a caller")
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
