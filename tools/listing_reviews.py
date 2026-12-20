"""Apply approved listing snapshots without changing any installable game bytes."""

import base64
import hashlib
import os
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
from urllib.parse import urlsplit

import reviewed
from package_limits import MAX_PAGES_SITE

PUBLIC = "/Arclet-Store/"
METADATA = {"name", "description", "cover", "icon_base64", "screenshots", "genre", "listing_review_id"}


def validate(record):
    if (not isinstance(record, dict) or record.get("kind") != "listing"
            or not isinstance(record.get("game"), str) or not reviewed.ID.fullmatch(record["game"])
            or type(record.get("id")) is not int or record["id"] < 1
            or any(not isinstance(record.get(k), str) or "\0" in record[k] or len(record[k].encode()) > limit
                   for k, limit in (("title", 96), ("title_en", 96), ("description", 4000), ("description_en", 4000)))
            or not (record["title"] or record["title_en"])):
        raise ValueError("invalid listing review")
    reviewed.review_genre(record)
    assets, remove = record.get("assets"), record.get("removed_assets")
    if (not isinstance(assets, dict) or set(assets) - reviewed.ASSET_SLOTS
            or any(not isinstance(v, str) or not reviewed.ASSET.fullmatch(v) for v in assets.values())
            or not isinstance(remove, list)
            or any(v not in ("cover", "icon") for v in remove)):
        raise ValueError("invalid listing media")
    screens = [v for k, v in assets.items() if k.startswith("screen")]
    if screens and (len(screens) < 2 or len(set(screens)) != len(screens)):
        raise ValueError("include two to six distinct screenshots, or keep the current gallery")


def registry_with(path, record=None):
    records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for game, saved in records.items():
        review, effective = saved["review"], saved["effective"]
        validate(review)
        validate(effective)
        if review["game"] != game or effective["game"] != game or review["id"] != effective["id"]:
            raise ValueError("listing registry Game ID or review ID mismatch")
    if record is not None:
        validate(record)
        game = record["game"]
        saved = records.get(game)
        previous = saved["review"] if saved else None
        if previous and (previous["id"] > record["id"] or previous["id"] == record["id"] and previous != record):
            raise ValueError("listing review superseded or changed during retry")
        if previous == record:
            return records
        records[game] = {"review": record, "effective": dict(
            record, assets=dict(record["assets"]), removed_assets=list(record["removed_assets"]))}
    return records


def effective_records(registry):
    return {game: entry["effective"] for game, entry in registry.items()}


def remember_media(registry, previous, record, last_build_review):
    """Preserve inherited listing metadata without changing the new review itself."""
    saved = previous.get(record["game"])
    if not saved or saved["review"]["id"] <= last_build_review or saved["review"] == record:
        return
    old = saved["effective"]
    effective = registry[record["game"]]["effective"]
    if "genre" not in effective and "genre" in old:
        effective["genre"] = old["genre"]
    assets, remove = effective["assets"], effective["removed_assets"]
    for key in ("cover", "icon"):
        if key not in assets and key not in remove:
            if key in old["assets"]:
                assets[key] = old["assets"][key]
            elif key in old["removed_assets"]:
                remove.append(key)
    if not any(k.startswith("screen") for k in assets):
        assets.update({k: v for k, v in old["assets"].items() if k.startswith("screen")})


def overlay(catalog, records, private, site, encode_icon, base_url="", required=None):
    found = False
    for game in catalog["games"]:
        gid = game["id"]
        record = records.get(gid)
        if not record or game.get("kind", "game") != "game":
            continue
        if record["id"] <= game.get("review_id", 0):
            if gid == required:
                raise ValueError("a newer full release superseded this listing review")
            continue
        found = found or gid == required
        if private is None:
            raise ValueError("private media checkout is required")
        if game.get("listing_review_id", 0) > record["id"]:
            raise ValueError("deployed listing is newer than this snapshot")
        prefix = base_url.rstrip("/") + "/" if base_url else ""
        folder = Path("listing-media") / gid / str(record["id"])
        images = {}
        for slot, filename in sorted(record["assets"].items()):
            match = reviewed.ASSET.fullmatch(filename)
            source = private / "assets" / gid / filename
            if not 1 <= source.stat().st_size <= 1024 * 1024:
                raise ValueError("image outside allowed size")
            data = source.read_bytes()
            if hashlib.sha512(data).hexdigest() != match[1]:
                raise ValueError("reviewed image hash mismatch")
            if slot == "icon":
                images[slot] = base64.b64encode(encode_icon(source)).decode("ascii")
            else:
                relative = folder / (f"{slot}.{match[2]}")
                dest = site / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                images[slot] = prefix + relative.as_posix()
        en, uk = record["title_en"], record["title"]
        game["name"] = {"en": en or uk, "uk": uk or en}
        en, uk = record["description_en"], record["description"]
        game["description"] = {"en": en or uk, "uk": uk or en}
        if (genre := reviewed.review_genre(record)) is not None:
            game["genre"] = genre
        for slot, key in (("cover", "cover"), ("icon", "icon_base64")):
            if slot in images:
                game[key] = images[slot]
            elif slot in record["removed_assets"]:
                game.pop(key, None)
        gallery = [images[k] for k in sorted(images) if k.startswith("screen")]
        if gallery:
            game["screenshots"] = gallery
        game["listing_review_id"] = record["id"]
    if required and not found:
        raise ValueError("the listing does not refer to a published game")


def package_integrity(catalog, site):
    """Check all main and per-architecture package files against the signed catalog."""
    result = {}
    for game in catalog["games"]:
        for entry in [game, *game.get("downloads", {}).values()]:
            url = urlsplit(entry["url"])
            name = url.path.removeprefix(PUBLIC)
            if (not re.fullmatch(r"games/[a-zA-Z0-9._-]+\.arc", name)
                    or url.query or url.fragment or not reviewed.HASH.fullmatch(entry["sha512"])):
                raise ValueError("invalid catalog download path")
            with (site / name).open("rb") as data:
                if os.fstat(data.fileno()).st_size != entry["size"]:
                    raise ValueError(f"published build hash mismatch: {name}")
                digest = hashlib.file_digest(data, "sha512").hexdigest()
            if digest != entry["sha512"]:
                raise ValueError(f"published build hash mismatch: {name}")
            result[name] = digest
    return result


def build_fields(catalog):
    return [{k: v for k, v in game.items() if k not in METADATA} for game in catalog["games"]]


def extract_site(archive, site):
    site.mkdir()
    with tarfile.open(archive, "r:*") as tar:
        seen = set()
        size = 0
        for item in tar.getmembers():
            path = PurePosixPath(item.name)
            if path.is_absolute() or ".." in path.parts or path in seen or not (item.isfile() or item.isdir()):
                raise ValueError("unexpected entry in deployed Pages artifact")
            seen.add(path)
            if item.isfile():
                size += item.size
                if size > MAX_PAGES_SITE:
                    raise ValueError("deployed Pages archive exceeds the site budget")
        tar.extractall(site, filter="data")


def verify_catalog(data, signature, root, verify):
    pub = root
    if len(signature) == 200:
        cert, signature = signature[:128], signature[128:]
        if cert[:8] != b"ARCC" + root[:4] or cert[40:64].rstrip(b"\0") != b"store" or not verify(root, cert[:64], cert[64:]):
            raise ValueError("invalid Store certificate in deployed artifact")
        pub = cert[8:40]
    if len(signature) != 72 or signature[:8] != b"ARSG" + pub[:4] or not verify(pub, data, signature[8:]):
        raise ValueError("deployed catalog signature is invalid")
