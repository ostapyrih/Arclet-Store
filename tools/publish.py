#!/usr/bin/env python3
"""Builds the store site: every game in store.json as a signed .arc, catalog.json and
catalog.json.sig (Arclet spec 7.1), motd.txt, and a small index page.

  python3 tools/publish.py --arclet ../Arclet --out site --key KEY [--cert CERT] [--base-url URL]

  --arclet   a checkout of the Arclet repository (SDK, tools, the games listed as arclet:)
  --key      signs the games and the catalog: the store key with --cert (CI), or a root
             key such as the Arclet checkout's keys/dev.key for testing on a dev build
  --cert     store.cert: the root's certificate for the store key, name "store"
"""
import argparse
import datetime
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin

import reviewed
import listing_reviews
import legacy_icons
import catalog_v1

HERE = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))



# Replace only the exact covers superseded by this Store art refresh.
# Later publisher uploads have their own immutable listing-media URLs.
COVER_REPLACEMENTS = {
    "microcity": "games/microcity/cover.png",
    "tinydungeon": "games/tinydungeon/cover.png",
    "ardubreakout": "games/ardubreakout/cover.svg",
}


ORIGINAL_COVER_RELEASES = {
    "microcity": (3, "1b40233af2fdbc1a5dc9100d9055807f4739c75a35db2feea11ec5d1cbd4f87a21d90fbadd454a97b4eb7e2d1fba184f5c7e1b3e9fa6c32851c63a59f324d4d7.png"),
    "tinydungeon": (5, "e6da56b0e5ca7eb2c35c97d3258623767e0c630870902718daceb27bb86e67fe5a30367c69253728367879c7f3a6d77348f95ddaecec59af5c4f7255997b84f4.png"),
}


def reuses_original_cover(game, listing):
    # Text-only reviews can carry the full original build asset set. An
    # identical image is not a request to undo the Store refresh.
    gid = game["id"]
    original = ORIGINAL_COVER_RELEASES.get(gid)
    if not original or not listing:
        return False
    review_id, filename = original
    return (game.get("review_id") == review_id
            and game.get("listing_review_id") == listing["id"]
            and listing["assets"].get("cover") == filename)


def add_store_covers(site, catalog, public_base, listings=None):
    """Apply editorial art without overriding future reviewed covers or removals."""
    covers = {cover.stem: cover for cover in (Path(HERE) / "covers").glob("*.svg")}
    for game in catalog["games"]:
        gid = game["id"]
        cover = covers.get(gid)
        if not cover:
            continue
        rel = Path("games", gid, "store-cover.svg")
        published_url = urljoin(public_base, rel.as_posix())
        current = urljoin(public_base, game["cover"]) if game.get("cover") else ""
        replaced = COVER_REPLACEMENTS.get(gid)
        original = (replaced and current == urljoin(public_base, replaced)
                    or reuses_original_cover(game, (listings or {}).get(gid)))
        if current and current != published_url and not original:
            continue
        # An explicit review which removed the cover must keep it absent.
        if not current and game.get("listing_review_id"):
            continue
        dest = site / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cover, dest)
        game["cover"] = published_url


def write_site(out, catalog, key, cert, sign, listings=None, *, mode="v1-only", public_base=catalog_v1.PUBLIC_BASE):
    if mode not in ("dual", "v1-only"):
        raise ValueError("catalog_mode must be dual or v1-only")
    site = Path(out)
    add_store_covers(site, catalog, public_base, listings)
    reviewed.seed_legacy_genres(catalog)
    legacy_icons.seed(catalog, listings or {})
    certificate = Path(cert).read_bytes() if cert else b""
    catalog_v1.write(site, catalog, key, certificate, sign, public_base)
    if mode == "dual":
        data = (json.dumps(catalog, ensure_ascii=False, indent=1) + "\n").encode()
        (site / "catalog.json").write_bytes(data)
        (site / "catalog.json.sig").write_bytes(certificate + sign(data, key))
    else:
        (site / "catalog.json").unlink(missing_ok=True)
        (site / "catalog.json.sig").unlink(missing_ok=True)
    rows = "\n".join(
        f"<tr><td>{html.escape(g['name']['en'])}</td><td>{html.escape(g['version'])}</td>"
        f"<td>{html.escape(g.get('description', {}).get('en', ''))}</td>"
        f"<td><a href=\"{html.escape(g['url'])}\">.arc</a></td></tr>" for g in catalog["games"] if g.get("kind") != "system")
    shutil.copyfile(Path(HERE, "favicon.svg"), Path(out, "favicon.svg"))
    (Path(out) / "index.html").write_text(
        "<!DOCTYPE html><html lang=\"en\"><meta charset=utf-8><title>Arclet Store</title>"
        '<link rel="icon" type="image/svg+xml" href="favicon.svg">'
        "<style>body{font:15px system-ui;max-width:52rem;margin:2rem auto;padding:0 1rem}"
        "td,th{padding:.3rem .6rem;text-align:left;border-bottom:1px solid #ddd}</style>"
        f"<h1>Arclet Store</h1><p>Games for <a href=\"https://github.com/ostapyrih/Arclet\">Arclet</a> consoles, "
        f"updated {html.escape(catalog['date'])}. The console reads <a href=v1/index.json>the signed catalog index</a>; "
        "install from Store on the console.</p>"
        f"<table><tr><th>Game</th><th>Version</th><th>About</th><th></th></tr>{rows}</table>\n")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arclet", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--cert")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--builds", help="checkout of the private build repository")
    ap.add_argument("--listing-base", help="tar artifact from the latest successful Pages deploy")
    a = ap.parse_args()
    arclet = os.path.abspath(a.arclet)
    out = os.path.abspath(a.out)
    key, cert = os.path.abspath(a.key), os.path.abspath(a.cert) if a.cert else None
    cfg = json.loads((Path(HERE) / "store.json").read_text(encoding="utf-8"))
    mode = cfg.get("catalog_mode", "v1-only")
    if mode not in ("dual", "v1-only"):
        ap.error("catalog_mode must be dual or v1-only")
    public_base = a.base_url.rstrip("/") + "/" if a.base_url else catalog_v1.PUBLIC_BASE
    os_tools = Path(arclet, "os", "tools")
    old_tools = Path(arclet, "sdk", "tools")
    sys.path.insert(0, str(os_tools if (os_tools / "arccatalog.py").is_file() else old_tools))
    import arcrelease
    import arccatalog

    listing_registry = Path(HERE) / "reviewed-listings.json"
    dispatch = json.loads(os.environ.get("REVIEWED_RELEASE") or "null")
    listing = dispatch if dispatch and dispatch.get("kind") == "listing" else None
    if bool(a.listing_base) != bool(listing):
        ap.error("listing reviews require the last deployed artifact; regular builds must not use it")
    previous_listings = listing_reviews.registry_with(listing_registry)
    listing_records = listing_reviews.registry_with(listing_registry, listing)
    if listing:
        import ed25519

        site = Path(out)
        listing_reviews.extract_site(a.listing_base, site)
        root = bytes.fromhex((Path(arclet) / "keys" / "project.pub").read_text().split()[0])
        catalog = catalog_v1.read(site, root, ed25519.verify, public_base, allow_legacy=mode == "dual")
        packages = listing_reviews.package_integrity(catalog, site)
        fields = listing_reviews.build_fields(catalog)
        last_build_review = next((g.get("review_id", 0) for g in catalog["games"] if g["id"] == listing["game"]), 0)
        listing_reviews.remember_media(listing_records, previous_listings, listing, last_build_review)
        listing_reviews.overlay(catalog, {listing["game"]: listing_records[listing["game"]]["effective"]},
                                Path(a.builds) if a.builds else None, site, arccatalog.encode_icon,
                                a.base_url, required=listing["game"])
        if fields != listing_reviews.build_fields(catalog) or packages != listing_reviews.package_integrity(catalog, site):
            raise ValueError("listing-only publishing must not change any game package")
        catalog["date"] = datetime.date.today().isoformat()
        write_site(out, catalog, key, cert, arcrelease.sign, listing_reviews.effective_records(listing_records),
                   mode=mode, public_base=public_base)
        listing_registry.write_text(json.dumps(listing_records, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")
        return

    registry = Path(HERE) / "reviewed-releases.json"
    sources = {}
    for g in cfg["games"]:
        src = Path(arclet, g[len("arclet:"):]) if g.startswith("arclet:") else Path(HERE, g)
        meta = json.loads((src / "game.json").read_text())
        if meta["id"] in sources:
            raise ValueError("duplicate Store source Game ID")
        sources[meta["id"]] = (src, meta)

    env = dict(os.environ, ARCLET_SIGN_KEY=key)
    if cert:
        env["ARCLET_SIGN_CERT"] = cert
    if os.path.isdir(out):
        shutil.rmtree(out)
    published = cfg.get("published_builds", {})
    expected_abi = arcrelease.abi()
    with tempfile.TemporaryDirectory(prefix="arclet-reviewed-") as tmp:
        work = Path(tmp)
        entries, packages = reviewed.prepare(
            registry, sources, published, a, work, arcrelease.sign)
        games = []
        for gid, (src, meta) in sources.items():
            if gid in packages:
                continue
            release = published.get(gid, {})
            source = release.get("source")
            if source:
                build_src = Path(arclet, source).resolve()
                if Path(arclet, "games").resolve() not in build_src.parents:
                    sys.exit(f"publish: {gid}: expected source inside Arclet's games directory")
            elif gid in cfg.get("system_apps", []) and meta.get("kind") == "system":
                build_src = src
            else:
                sys.exit(f"publish: {gid}: expected a system app or a Developer Console build")
            print(f"publish: building {gid}", flush=True)
            package = Path(arclet, "build", "games", gid + ".arc")
            package.unlink(missing_ok=True)
            subprocess.run([os.path.join(arclet, "arclet"), "build", build_src], cwd=arclet, env=env, check=True)
            if source:
                arc = arccatalog.read_arc(package)
                if (arc["id"] != gid or arc["author"] != meta.get("author") or arc.get("kind")
                        or arc["version"] != release["version"] or arc["abi"] != expected_abi):
                    sys.exit(f"publish: {gid}: rebuilt game does not match its Store release")
                build_meta = json.loads((build_src / "game.json").read_text())
                listing = work / gid
                listing.mkdir()
                if cover := meta.get("cover"):
                    shutil.copyfile(src / cover, listing / Path(cover).name)
                    meta = dict(meta, cover=Path(cover).name)
                if icon := meta.get("icon"):
                    shutil.copyfile(src / icon, listing / Path(icon).name)
                    meta = dict(meta, icon=Path(icon).name)
                (listing / "game.json").write_text(json.dumps(dict(meta, min_system=build_meta["min_system"])))
                packages[gid] = (listing, package)
            else:
                games.append((src, package))
        games += list(packages.values())
        arccatalog.make(out, key, cert, datetime.date.today().isoformat(), games, a.base_url)
        for game, (folder, _) in packages.items():
            if game not in entries:
                folder = Path(HERE, "screenshots", game)
            for image in folder.glob(reviewed.SCREENSHOT_GLOB):
                dest = Path(out, "games", game, image.name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(image, dest)
    shutil.copy(os.path.join(HERE, "motd.txt"), os.path.join(out, "motd.txt"))

    catalog = json.load(open(os.path.join(out, "catalog.json")))
    prefix = a.base_url.rstrip("/") + "/" if a.base_url else ""
    for game in catalog["games"]:
        gid = game["id"]
        if record := entries.get(gid):
            game.update(build_sha512=record["sha512"], review_id=record["id"])
        publisher = entries.get(gid, {}).get("publisher")
        if publisher or gid in cfg.get("published_builds", {}):
            game["publisher"] = publisher or "Arclet Store"
        screenshots = sorted(Path(out, "games", gid).glob(reviewed.SCREENSHOT_GLOB))
        if 2 <= len(screenshots) <= 6:
            game["screenshots"] = [prefix + str(image.relative_to(out)) for image in screenshots]
    listing_reviews.overlay(catalog, listing_reviews.effective_records(listing_records), Path(a.builds) if a.builds else None,
                            Path(out), arccatalog.encode_icon, a.base_url)
    write_site(out, catalog, key, cert, arcrelease.sign, listing_reviews.effective_records(listing_records),
                   mode=mode, public_base=public_base)
    print(f"publish: {out}: {len(catalog['games'])} games")
    if os.environ.get("REVIEWED_RELEASE"):
        registry.write_text(json.dumps(entries, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
