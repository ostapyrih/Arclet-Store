#!/usr/bin/env python3
"""Build the store site: approved builds signed for each target, the signed /v1/ catalog,
motd.txt and a small index page.

  python3 tools/publish.py --arclet ../Arclet --builds ../Arclet-Builds --out site --key KEY --cert CERT

  --arclet   a checkout of the Arclet repository (tools and the system modules in store.json)
  --builds   a checkout of the private build repository
  --key      the store key; --cert is the root's certificate for it, name "store"

REVIEWED_RELEASE holds one approval from the Developer Console. It joins
reviewed-releases.json or reviewed-listings.json. The whole site is made again from
those two files, so a failed run leaves nothing to repair.
"""
import argparse
import base64
import datetime
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import catalog_v1
import default_icons
import previous
import reviewed

HERE = Path(__file__).resolve().parents[1]
MAX_SITE = 950_000_000  # leaves headroom below the GitHub Pages limit


def approvals(dispatch):
    releases = reviewed.load(HERE / "reviewed-releases.json", reviewed.check_release)
    listings = reviewed.load(HERE / "reviewed-listings.json", reviewed.check_listing)
    if dispatch and dispatch.get("kind") == "listing":
        listings = reviewed.accept_listing(listings, releases, dispatch)
    elif dispatch:
        releases = reviewed.accept_release(releases, dispatch)
    # A newer release carries its own listing.
    listings = {game: r for game, r in listings.items() if game in releases and r["id"] > releases[game]["id"]}
    return releases, listings


def system_modules(arclet, sources, key, cert):
    """The Store's own apps and drivers, the only code compiled here."""
    env = dict(os.environ, ARCLET_SIGN_KEY=str(key), ARCLET_SIGN_CERT=str(cert))
    for source in sources:
        folder = arclet / source
        meta = json.loads((folder / "game.json").read_text(encoding="utf-8"))
        if meta.get("kind") not in ("system", "driver"):
            sys.exit(f"publish: {source} is not a system app or a driver")
        print(f"publish: building {meta['id']}", flush=True)
        subprocess.run([arclet / "arclet", "build", folder], cwd=arclet, env=env, check=True)
        yield folder, {t: arclet / "build/games" / f"{meta['id']}.{t}.arc" for t in reviewed.TARGETS}


def add_store_art(site, row, listing, prefix):
    """Store drawings for games approved without a cover or icon; a removal is respected."""
    removed = (listing or {}).get("removed_assets", [])
    cover = HERE / "covers" / (row["id"] + ".svg")
    if "cover" not in row and "cover" not in removed and cover.exists():
        path = Path("games", row["id"], "store-cover.svg")
        (site / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cover, site / path)
        row["cover"] = prefix + path.as_posix()
    if "icon_base64" not in row and "icon" not in removed and row["id"] in default_icons.ART:
        row["icon_base64"] = default_icons.default_icon(row["id"])


def write_index(site, games, date):
    rows = "\n".join(
        f"<tr><td>{html.escape(g['name']['en'])}</td><td>{html.escape(g['version'])}</td>"
        f"<td>{html.escape(g['description'].get('en', ''))}</td><td>"
        + " ".join(f'<a href="{html.escape(p["url"])}">{html.escape(t)}</a>' for t, p in g["targets"].items())
        + "</td></tr>" for g in games)
    shutil.copyfile(HERE / "favicon.svg", site / "favicon.svg")
    (site / "index.html").write_text(
        "<!DOCTYPE html><html lang=\"en\"><meta charset=utf-8><title>Arclet Store</title>"
        '<link rel="icon" type="image/svg+xml" href="favicon.svg">'
        "<style>body{font:15px system-ui;max-width:52rem;margin:2rem auto;padding:0 1rem}"
        "td,th{padding:.3rem .6rem;text-align:left;border-bottom:1px solid #ddd}</style>"
        f"<h1>Arclet Store</h1><p>Games for <a href=\"https://github.com/ostapyrih/Arclet\">Arclet</a> consoles, "
        f"updated {date}. The console reads <a href=v1/index.json>the signed catalog index</a>; "
        "install from Store on the console.</p>"
        f"<table><tr><th>Game</th><th>Version</th><th>About</th><th>Packages</th></tr>{rows}</table>\n",
        encoding="utf-8")


def publish(site, releases, listings, modules, private, key, cert, unlisted, base, archive=None):
    """Make the complete site from the approvals and the built system modules."""
    import arccatalog
    import arcrelease

    prefix = base.rstrip("/") + "/"
    certificate = Path(cert).read_bytes()
    system = [arccatalog.entry(folder, packages, base, site) for folder, packages in modules]
    games = []
    with tempfile.TemporaryDirectory(prefix="arclet-reviewed-") as work:
        for game, record in sorted(releases.items(), key=lambda item: -item[1]["id"]):
            folder = Path(work, game)
            packages = reviewed.materialize(record, private, folder, lambda body: arcrelease.sign(body, str(key)), certificate)
            if game in unlisted:
                continue
            row = arccatalog.entry(folder, packages, base, site)
            reviewed.describe(row, record)
            screens = [p for slot in reviewed.SCREENS for p in sorted(folder.glob(slot + ".*"))]
            for image in screens:
                (site / "games" / game).mkdir(exist_ok=True)
                shutil.copyfile(image, site / "games" / game / image.name)
            if screens:
                row["screenshots"] = [f"{prefix}games/{game}/{image.name}" for image in screens]
            listing = listings.get(game)
            if listing:
                reviewed.apply_listing(row, listing, private, site, prefix,
                                       lambda path: base64.b64encode(arccatalog.encode_icon(path)).decode("ascii"))
            add_store_art(site, row, listing, prefix)
            games.append(row)
    date = datetime.date.today().isoformat()
    catalog_v1.write(site, date, system, games, lambda data: certificate + arcrelease.sign(data, str(key)), prefix)
    shutil.copyfile(HERE / "motd.txt", site / "motd.txt")
    write_index(site, games, date)
    previous.keep(site, archive, prefix)
    if sum(p.stat().st_size for p in site.rglob("*") if p.is_file()) > MAX_SITE:
        raise ValueError(f"the site is larger than {MAX_SITE} bytes")
    return games


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("arclet", "builds", "out", "key", "cert"):
        ap.add_argument("--" + name, required=True, type=lambda p: Path(p).resolve())
    ap.add_argument("--base-url", default=catalog_v1.PUBLIC_BASE)
    ap.add_argument("--previous", type=Path, help="artifact.tar of the last Pages deployment")
    a = ap.parse_args()
    if a.out.exists():
        ap.error(f"{a.out} already exists")
    sys.path.insert(0, str(a.arclet / "os/tools"))
    config = json.loads((HERE / "store.json").read_text(encoding="utf-8"))
    releases, listings = approvals(json.loads(os.environ.get("REVIEWED_RELEASE") or "null"))
    a.out.mkdir(parents=True)
    games = publish(a.out, releases, listings, system_modules(a.arclet, config["system"], a.key, a.cert),
                    a.builds, a.key, a.cert, set(config["unlisted_games"]), a.base_url, a.previous)
    reviewed.save(HERE / "reviewed-releases.json", releases)
    reviewed.save(HERE / "reviewed-listings.json", listings)
    print(f"publish: {a.out}: {len(games)} games")


if __name__ == "__main__":
    main()
