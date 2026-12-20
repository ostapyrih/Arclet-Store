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
from copy import deepcopy
import datetime
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin

import reviewed
from archived_source import ArchivedSource, OIDC_ENV, SourceError, source_reference
import listing_reviews
import legacy_icons
import catalog_v1
import catalog_v2
import published_baseline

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


def write_catalogs(site, catalog, key, certificate, sign, public_base, *, include_v2=False):
    legacy = catalog_v2.legacy_projection(catalog)
    include_v2 = include_v2 or (site / "v2").exists()
    if not include_v2 and len(legacy["games"]) != len(catalog["games"]):
        raise ValueError("oversized reviewed game requires explicitly enabled catalog_v2")
    catalog_v1.write(site, legacy, key, certificate, sign, public_base)
    if include_v2:
        catalog_v2.write(site, catalog, key, certificate, sign, public_base)
    return legacy


def write_site(out, catalog, key, cert, sign, listings=None, *, mode="v1-only",
               public_base=catalog_v1.PUBLIC_BASE, include_v2=False, curate_ids=None):
    if mode not in ("dual", "v1-only"):
        raise ValueError("catalog_mode must be dual or v1-only")
    site = Path(out)
    curated = catalog if curate_ids is None else dict(
        catalog, games=[game for game in catalog["games"] if game["id"] in curate_ids])
    add_store_covers(site, curated, public_base, listings)
    reviewed.seed_legacy_genres(curated)
    legacy_icons.seed(curated, listings or {})
    # A full or listing-only publish can reuse rows from a verified older
    # revision. Strip the inactive setting in the new metadata, never while
    # decoding old signatures or copying their exact game or media bytes.
    for game in curated["games"]:
        sessions = game.get("sessions")
        if isinstance(sessions, dict) and "save" in sessions:
            game["sessions"] = {k: v for k, v in sessions.items() if k != "save"}
    certificate = Path(cert).read_bytes() if cert else b""
    legacy = write_catalogs(site, catalog, key, certificate, sign, public_base, include_v2=include_v2)
    if mode == "dual":
        data = (json.dumps(legacy, ensure_ascii=False, indent=1) + "\n").encode()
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
    catalog_v2.check_pages_budget(site)

def apply_store_visibility(catalog, unlisted):
    """Hide selected games from discovery without deleting builds or review records."""
    return dict(catalog, games=[
        row for row in catalog["games"]
        if row.get("kind") in ("system", "driver") or row["id"] not in unlisted
    ])


def restore_legacy_icons(archive, destination, root, verify, key, certificate, sign,
                         listings, public_base=catalog_v1.PUBLIC_BASE, *, include_v2=False):
    """Republish verified Pages with only Store-owned icon defaults added."""
    if not archive or destination.exists():
        raise ValueError("icon-only publish requires a Pages archive and fresh output")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".store-icons-", dir=destination.parent) as temp:
        site = Path(temp) / "site"
        catalog = published_baseline.restore(archive, site, root, verify, public_base)
        if any((site / name).exists() for name in ("catalog.json", "catalog.json.sig")):
            raise ValueError("icon-only publish requires an existing v1-only Pages artifact")
        visible = {game["id"] for game in catalog["games"] if game.get("kind") in (None, "", "game")}
        if not legacy_icons.ART.keys() <= visible:
            raise ValueError("a Store-owned icon target is missing from this Pages revision")
        original = deepcopy(catalog)
        packages = listing_reviews.package_integrity(original, site)
        added = legacy_icons.seed(catalog, listings)
        expected = deepcopy(original)
        for row in expected["games"]:
            if row["id"] in added:
                row["icon_base64"] = legacy_icons.default_icon(row["id"])
        if catalog != expected:
            raise ValueError("icon-only publish changed unrelated catalog metadata")
        write_catalogs(site, catalog, key, certificate, sign, public_base, include_v2=include_v2)
        catalog_v2.check_pages_budget(site)
        if (published_baseline.read_site(site, root, verify, public_base) != expected
                or listing_reviews.package_integrity(expected, site) != packages):
            raise ValueError("new signed Store revision did not preserve the published artifacts")
        site.rename(destination)
    return added


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arclet", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--key")
    ap.add_argument("--cert")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--builds", help="checkout of the private build repository")
    ap.add_argument("--listing-base", help="tar artifact from the latest successful Pages deploy")
    ap.add_argument("--published-base", help="verified signed Pages tar, for an offline full or catalog-only publish")
    ap.add_argument("--archive-game-only", action="store_true",
                    help="sign an approved archived game, retaining verified existing system apps and drivers")
    ap.add_argument("--catalog-v1-only", action="store_true", help="carry unchanged signed Pages into a v1-only output")

    ap.add_argument("--restore-legacy-icons", action="store_true", help="restore only Store-owned icons from an unchanged signed Pages archive")

    a = ap.parse_args()
    arclet = os.path.abspath(a.arclet)
    out = os.path.abspath(a.out)
    key = os.path.abspath(a.key) if a.key else None
    cert = os.path.abspath(a.cert) if a.cert else None
    cfg = json.loads((Path(HERE) / "store.json").read_text(encoding="utf-8"))
    unlisted = cfg.get("unlisted_games", [])
    if not isinstance(unlisted, list) or any(
        not isinstance(game, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", game)
        for game in unlisted
    ):
        ap.error("unlisted_games must be a list of game IDs")
    unlisted = set(unlisted)
    mode = cfg.get("catalog_mode", "v1-only")
    if mode not in ("dual", "v1-only"):
        ap.error("catalog_mode must be dual or v1-only")
    include_v2 = cfg.get("catalog_v2", False)
    if type(include_v2) is not bool:
        ap.error("catalog_v2 must be a boolean")
    public_base = a.base_url.rstrip("/") + "/" if a.base_url else catalog_v1.PUBLIC_BASE
    os_tools = Path(arclet, "os", "tools")
    old_tools = Path(arclet, "sdk", "tools")
    sys.path.insert(0, str(os_tools if (os_tools / "arccatalog.py").is_file() else old_tools))
    listing_registry = Path(HERE) / "reviewed-listings.json"
    dispatch = json.loads(os.environ.get("REVIEWED_RELEASE") or "null")
    listing = dispatch if dispatch and dispatch.get("kind") == "listing" else None
    archived_source = None
    byte_count = os.environ.get("ARCLET_STORE_ARCHIVED_SOURCE_BYTES", "")
    if byte_count:
        if (not include_v2 or not isinstance(dispatch, dict) or not dispatch
                or listing or a.restore_legacy_icons or a.catalog_v1_only
                or cfg.get("catalog_replay_revision") is not None):
            ap.error("archived build fetch needs an approved build dispatch and catalog_v2 enabled")
        if any(os.environ.get(key) != value for key, value in {
            "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main", "GITHUB_REF_PROTECTED": "true",
            "GITHUB_REPOSITORY": "ostapyrih/Arclet-Store", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_WORKFLOW_REF": "ostapyrih/Arclet-Store/.github/workflows/publish.yml@refs/heads/main",
        }.items()):
            ap.error("archived build fetch requires a new main Store Actions dispatch, not a workflow rerun")
        try:
            source_reference(dispatch)
            archived_source = ArchivedSource(byte_count, os.environ.get("ARCLET_STORE_SOURCE_ORIGIN"))
        except SourceError as exc:
            ap.error(str(exc))
    if a.archive_game_only and (archived_source is None or not key or not cert or not a.builds):
        ap.error("archive-only publishing requires approved archived source, Store certificate and private media checkout")
    replay_revision = cfg.get("catalog_replay_revision")
    if replay_revision is not None and (not isinstance(replay_revision, str)
                                        or not re.fullmatch(r"[0-9a-f]{64}", replay_revision)):
        ap.error("catalog_replay_revision must be a signed v1 revision (64 lowercase hexadecimal characters)")
    if a.restore_legacy_icons:
        if mode != "v1-only" or dispatch or a.listing_base or replay_revision or a.catalog_v1_only:
            ap.error("icon-only publish requires v1-only mode and no release dispatch or conversion")
        if not key or not cert or not a.published_base or a.builds:
            ap.error("icon-only publish needs --published-base, --key, --cert and no private build checkout")
        import arcrelease
        import ed25519
        root = bytes.fromhex((Path(arclet) / "keys" / "project.pub").read_text().split()[0])
        entries = listing_reviews.effective_records(listing_reviews.registry_with(listing_registry))
        added = restore_legacy_icons(a.published_base, Path(out), root, ed25519.verify, key,
                                     Path(cert).read_bytes(), arcrelease.sign, entries, public_base,
                                     include_v2=include_v2)
        print(f"Restored Store-owned icons: {', '.join(sorted(added)) or 'none needed'}")
        return
    if a.catalog_v1_only or replay_revision:
        if mode != "v1-only" or dispatch or a.listing_base:
            ap.error("catalog-only conversion requires catalog_mode v1-only and no release dispatch")
        import ed25519
        root = bytes.fromhex((Path(arclet) / "keys" / "project.pub").read_text().split()[0])
        destination = Path(out)
        if destination.exists():
            ap.error("catalog-only conversion requires a fresh output directory")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".store-replay-", dir=destination.parent) as temp:
            site = Path(temp) / "site"
            published_baseline.restore(a.published_base, site, root, ed25519.verify, public_base, site_shell=True)
            revision = json.loads((site / "v1/index.json").read_bytes())["revision"]
            if replay_revision and revision != replay_revision:
                ap.error(f"verified Store revision {revision} does not match the waiting cutover {replay_revision}")
            published_baseline.convert_to_v1(site)
            site.rename(destination)
        print(f"Replayed signed Store revision {revision} without signing.")
        return
    if not key:
        ap.error("--key is required to sign a full or listing publish")
    import arcrelease
    import arccatalog
    if a.published_base and listing:
        ap.error("use --listing-base for an offline listing publish")
    if a.listing_base and not listing:
        ap.error("--listing-base is only for a listing dispatch")
    previous_listings = listing_reviews.registry_with(listing_registry)
    listing_records = listing_reviews.registry_with(listing_registry, listing)
    if listing:
        import ed25519

        site = Path(out)
        root = bytes.fromhex((Path(arclet) / "keys" / "project.pub").read_text().split()[0])
        if a.listing_base and mode == "dual":
            listing_reviews.extract_site(a.listing_base, site)
            catalog = published_baseline.read_site(site, root, ed25519.verify, public_base, allow_legacy=True)
        else:
            catalog = published_baseline.restore(a.listing_base, site, root, ed25519.verify, public_base, site_shell=True)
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
        write_site(out, apply_store_visibility(catalog, unlisted), key, cert, arcrelease.sign,
                   listing_reviews.effective_records(listing_records),
                   mode=mode, public_base=public_base, include_v2=include_v2)
        listing_registry.write_text(json.dumps(listing_records, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                    encoding="utf-8")
        return

    registry = Path(HERE) / "reviewed-releases.json"
    sources = {}
    for g in ([] if a.archive_game_only else cfg["games"]):
        src = Path(arclet, g[len("arclet:"):]) if g.startswith("arclet:") else Path(HERE, g)
        meta = json.loads((src / "game.json").read_text())
        if meta["id"] in sources:
            raise ValueError("duplicate Store source Game ID")
        sources[meta["id"]] = (src, meta)

    env = dict(os.environ, ARCLET_SIGN_KEY=key)
    for credential in OIDC_ENV:
        env.pop(credential, None)
    if cert:
        env["ARCLET_SIGN_CERT"] = cert
    published = cfg.get("published_builds", {})
    with tempfile.TemporaryDirectory(prefix="arclet-reviewed-") as tmp:
        work = Path(tmp)
        import ed25519
        root = bytes.fromhex((Path(arclet) / "keys" / "project.pub").read_text().split()[0])
        previous_site = work / "frozen-pages"
        previous = published_baseline.restore(a.published_base, previous_site, root, ed25519.verify, public_base)
        include_v2 = include_v2 or (previous_site / "v2").exists()
        if a.archive_game_only:
            # One archive review cannot replace any system app, driver, or
            # unrelated game. All of these rows are from the signed baseline,
            # not from a mutable source checkout or caller-supplied selector.
            frozen = {row["id"]: row for row in previous["games"]}
            if frozen.get(dispatch["game"], {}).get("kind") in {"system", "driver"}:
                ap.error("an archived native game cannot replace a system app or driver")
        else:
            frozen = {row["id"]: row for row in previous["games"] if row.get("kind") != "system"}
            # Full legacy publishing uses the existing ABI migration registry.
            reviewed_ids = set(json.loads(registry.read_text())) if registry.exists() else set()
            frozen = {gid: row for gid, row in frozen.items() if gid in reviewed_ids or gid in published}
        try:
            entries, packages = reviewed.prepare(registry, sources, published, a, work, arcrelease.sign, frozen,
                                                 archived_source=archived_source)
        except SourceError as exc:
            ap.error(str(exc))
        games = []
        for gid, (src, meta) in sources.items():
            if gid in packages or gid in frozen:
                continue
            system_app = gid in cfg.get("system_apps", []) and meta.get("kind") == "system"
            driver = gid in cfg.get("drivers", []) and meta.get("kind") == "driver"
            if not (system_app or driver):
                sys.exit(f"publish: {gid}: expected a system app, a driver or a Developer Console build")
            print(f"publish: building {gid}", flush=True)
            package = Path(arclet, "build", "games", gid + ".arc")
            package.unlink(missing_ok=True)
            subprocess.run([os.path.join(arclet, "arclet"), "build", src], cwd=arclet, env=env, check=True)
            games.append((src, package))
        if os.path.isdir(out):
            shutil.rmtree(out)
        replaced = set(packages)
        games += list(packages.values())
        arccatalog.make(out, key, cert, datetime.date.today().isoformat(), games, a.base_url)
        # arccatalog initializes the output games folder. Keep any freshly
        # emitted package/media, then carry forward other verified files.
        def copy_frozen(source, target):
            if not Path(target).exists():
                shutil.copyfile(source, target)
        shutil.copytree(previous_site / "games", Path(out, "games"),
                        dirs_exist_ok=True, copy_function=copy_frozen)
        if a.archive_game_only and (previous_site / "listing-media").is_dir():
            shutil.copytree(previous_site / "listing-media", Path(out, "listing-media"),
                            dirs_exist_ok=True, copy_function=copy_frozen)
        new_screenshots = {}
        for game, (folder, _) in packages.items():
            new_screenshots[game] = []
            for image in sorted(folder.glob(reviewed.SCREENSHOT_GLOB)):
                dest = Path(out, "games", game, image.name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(image, dest)
                new_screenshots[game].append(dest)
    shutil.copy(os.path.join(HERE, "motd.txt"), os.path.join(out, "motd.txt"))

    catalog = json.load(open(os.path.join(out, "catalog.json")))
    catalog["games"].extend(row for game, row in frozen.items() if game not in replaced)
    prefix = a.base_url.rstrip("/") + "/" if a.base_url else ""
    for game in catalog["games"]:
        gid = game["id"]
        if gid in frozen and gid not in replaced:
            continue
        if record := entries.get(gid):
            reviewed.annotate_catalog_game(game, record)
        publisher = entries.get(gid, {}).get("publisher")
        if publisher or gid in cfg.get("published_builds", {}):
            game["publisher"] = publisher or "Arclet Store"
        screenshots = new_screenshots.get(gid, [])
        if 2 <= len(screenshots) <= 6:
            game["screenshots"] = [prefix + str(image.relative_to(out)) for image in screenshots]
    if not a.archive_game_only:
        listing_reviews.overlay(catalog, listing_reviews.effective_records(listing_records), Path(a.builds) if a.builds else None,
                                Path(out), arccatalog.encode_icon, a.base_url)
    listing_reviews.package_integrity(catalog, Path(out))
    hidden_ids = (unlisted & replaced) if a.archive_game_only else unlisted
    write_site(out, apply_store_visibility(catalog, hidden_ids), key, cert, arcrelease.sign,
               listing_reviews.effective_records(listing_records),
               mode=mode, public_base=public_base, include_v2=include_v2,
               curate_ids=replaced if a.archive_game_only else None)
    print(f"publish: {out}: {len(catalog['games'])} games")
    if os.environ.get("REVIEWED_RELEASE"):
        registry.write_text(json.dumps(entries, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
