"""Publish and verify revision-scoped signed catalog documents."""

import base64
import binascii
import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import unquote, urljoin, urlsplit

import listing_reviews
import reviewed
from package_limits import MAX_GAME_PACKAGE, MAX_SYSTEM_PACKAGE, MAX_PAGES_SITE

PUBLIC_BASE = "https://ostapyrih.github.io/Arclet-Store/"
FORMAT = 1
PAGE_GAMES = 8
PAGE_BYTES = 8192
DETAIL_BYTES = SYSTEM_BYTES = 16384
INDEX_BYTES = 1024
MAX_GAMES = 4096
MAX_SYSTEM = 8
REVISION = re.compile(r"[0-9a-f]{64}")
SUMMARY_FIELDS = ("genre", "version", "size", "arch", "min_system", "abi", "manifest",
                  "display", "requires", "icon_base64", "cover", "kind")


# What a console picks a driver by (Arclet os/kernel/loader/driver_pick.h): the interface it
# provides at a version, the hardware it needs and a priority. A record without them would
# be skipped by every console, so it is not published.
DRIVER_PROVIDES = {"render3d"}
DRIVER_HARDWARE = {"color-display", "mono-display", "psram", "sd", "speaker", "piezo", "wifi", "gamepad"}


def check_driver(game):
    d = game.get("driver")
    if (not isinstance(d, dict) or set(d) != {"provides", "version", "priority", "hardware"}
            or d["provides"] not in DRIVER_PROVIDES
            or type(d["version"]) is not int or not 1 <= d["version"] <= 255
            or type(d["priority"]) is not int or not 0 <= d["priority"] <= 65535
            or not isinstance(d["hardware"], list) or len(set(d["hardware"])) != len(d["hardware"])
            or not set(d["hardware"]) <= DRIVER_HARDWARE):
        raise ValueError(f"driver {game.get('id')!r}: what it provides, its version, priority and hardware")

def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def date_string(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("invalid catalog date")
    datetime.date.fromisoformat(value)
    return value


def absolute_url(value, public_base):
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 512:
        raise ValueError("invalid catalog asset URL")
    root = urlsplit(public_base)
    result = urljoin(public_base, value)
    parsed = urlsplit(result)
    path = unquote(parsed.path)
    if (root.scheme != "https" or not root.hostname or root.username or root.password or
            root.query or root.fragment or not root.path.endswith("/") or
            parsed.scheme != root.scheme or parsed.netloc != root.netloc or not path.startswith(root.path) or
            path == root.path or parsed.query or parsed.fragment or "\\" in path or
            any(part in (".", "..") for part in path.split("/")) or
            any(ord(c) < 33 or ord(c) == 127 for c in path) or len(result.encode("utf-8")) > 512):
        raise ValueError("catalog asset must use its HTTPS Store root")
    return result


def packages(row):
    variants = row.get("downloads", {})
    if not isinstance(variants, dict):
        raise ValueError("invalid catalog downloads")
    for entry in (row, *variants.values()):
        if not isinstance(entry, dict) or type(entry.get("size")) is not int or entry["size"] < 1:
            raise ValueError("invalid signed package size")
        yield entry


def check_pages_budget(site):
    total = sum(path.stat().st_size for path in Path(site).rglob("*") if path.is_file())
    if total > MAX_PAGES_SITE:
        raise ValueError(f"Store site exceeds the {MAX_PAGES_SITE}-byte Pages budget")


def normalized_records(catalog, public_base):
    seen = set()
    system, games = [], []
    for original in catalog["games"]:
        if not isinstance(original, dict):
            raise ValueError("invalid Store record")
        game = dict(original)
        gid = game.get("id")
        if not isinstance(gid, str) or not reviewed.ID.fullmatch(gid) or gid in seen:
            raise ValueError("invalid or duplicate Store Game ID")
        seen.add(gid)
        if game.get("sessions") and (not isinstance(game.get("build_sha512"), str)
                                     or not re.fullmatch(r"[a-f0-9]{128}", game["build_sha512"])):
            raise ValueError(f"{gid!r} sessions require the approved source build digest")
        game["url"] = absolute_url(game["url"], public_base)
        if "cover" in game:
            game["cover"] = absolute_url(game["cover"], public_base)
        if "screenshots" in game:
            if not isinstance(game["screenshots"], list) or len(game["screenshots"]) > 6:
                raise ValueError("invalid catalog screenshots")
            game["screenshots"] = [absolute_url(v, public_base) for v in game["screenshots"]]
        limit = MAX_SYSTEM_PACKAGE if game.get("kind") in ("system", "driver") else MAX_GAME_PACKAGE
        for package in packages(game):
            if package["size"] > limit:
                raise ValueError(f"{gid!r} final signed package exceeds {limit} bytes")
            if not isinstance(package.get("sha512"), str) or not re.fullmatch(r"[a-f0-9]{128}", package["sha512"]):
                raise ValueError("invalid catalog package digest")
        if "downloads" in game:
            if not isinstance(game["downloads"], dict):
                raise ValueError("invalid catalog downloads")
            game["downloads"] = {arch: dict(v, url=absolute_url(v["url"], public_base))
                                 for arch, v in game["downloads"].items()}
        if "icon_base64" in game:
            try:
                raw = base64.b64decode(game["icon_base64"], validate=True)
            except (TypeError, ValueError, binascii.Error) as e:
                raise ValueError("invalid catalog game icon") from e
            if len(raw) != 256 or base64.b64encode(raw).decode() != game["icon_base64"]:
                raise ValueError("invalid catalog game icon")
        if game.get("kind") == "driver":
            check_driver(game)
        if game.get("kind") in ("system", "driver"):  # drivers come with the system list
            system.append(game)
        elif game.get("kind") in (None, "", "game"):
            games.append(game)
        else:
            raise ValueError("unknown catalog record kind")
    if len(games) > MAX_GAMES or len(system) > MAX_SYSTEM:
        raise ValueError("catalog contains too many games or system apps")
    # Keep curated public order. Only system entries are sorted since they
    # are not displayed in public pages and are looked up independently by ID.
    return sorted(system, key=lambda g: g["id"]), games


def clipped(text, limit):
    if not isinstance(text, str):
        raise ValueError("catalog text must be a string")
    encoded = text.strip().encode("utf-8")
    if len(encoded) <= limit:
        return encoded.decode("utf-8")
    return encoded[:limit - 3].decode("utf-8", errors="ignore").rstrip() + "…"


def localized(game, key, limit):
    strings = game.get(key, {})
    if not isinstance(strings, dict):
        raise ValueError("catalog localized text must be a map")
    return {lang: clipped(strings.get(lang, ""), limit) for lang in ("en", "uk")}


def summary(game):
    row = {key: game[key] for key in SUMMARY_FIELDS if key in game}
    row.update(id=game["id"], name=localized(game, "name", 96),
               description=localized(game, "description", 128))
    for label in ("author", "publisher"):
        if game.get(label):
            row[label] = clipped(game[label], 96)
    if game.get("server"):
        row["server"] = game["server"]
    if game.get("sessions"):
        row["sessions"] = True
    return row


def bounded(value, limit, label):
    data = wire(value)
    if len(data) > limit:
        raise ValueError(f"{label} exceeds {limit} bytes")
    return data


def documents(catalog, public_base=PUBLIC_BASE):
    date = date_string(catalog.get("date"))
    system, games = normalized_records(catalog, public_base)
    canonical = wire(dict(format=FORMAT, max_game_package_bytes=MAX_GAME_PACKAGE, date=date, system=system, games=games))
    revision = hashlib.sha256(canonical).hexdigest()
    header = dict(format=FORMAT, revision=revision)
    prefix = f"{revision}/"
    outputs = {}
    chunk, page = [], 1
    for game in games:
        outputs[f"{prefix}games/{game['id']}.json"] = bounded(dict(header, game=game), DETAIL_BYTES, "game detail")
        row = summary(game)
        if chunk and (len(chunk) >= PAGE_GAMES or len(wire(dict(header, page=page, games=[*chunk, row]))) > PAGE_BYTES):
            outputs[f"{prefix}pages/{page}.json"] = bounded(dict(header, page=page, games=chunk), PAGE_BYTES, "page")
            chunk, page = [], page + 1
        chunk.append(row)
    if chunk:
        outputs[f"{prefix}pages/{page}.json"] = bounded(dict(header, page=page, games=chunk), PAGE_BYTES, "page")
    outputs[f"{prefix}system.json"] = bounded(dict(header, games=system), SYSTEM_BYTES, "system catalog")
    outputs["index.json"] = bounded(dict(header, max_game_package_bytes=MAX_GAME_PACKAGE, date=date, pages=page if chunk else 0, total=len(games)), INDEX_BYTES, "index")
    return outputs


def write(site, catalog, key, certificate, sign, public_base=PUBLIC_BASE):
    outputs = documents(catalog, public_base)
    site = Path(site)
    version = "v1"
    with tempfile.TemporaryDirectory(prefix=f".{version}-stage-", dir=site) as stage:
        staging = Path(stage, version)
        for path, data in outputs.items():
            dest = staging / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            dest.with_suffix(".json.sig").write_bytes(certificate + sign(data, key))
        # Listing-only artifacts carry a previous v1 tree. Keep just the new
        # revision; clients fetch the current index before requesting its files.
        current = site / version
        if current.exists():
            shutil.rmtree(current)
        staging.rename(current)


def read_limited(path, limit):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds {limit} bytes")
    return data


def unique_key_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key in catalog JSON")
        out[key] = value
    return out


def read(site, root, verify, public_base=PUBLIC_BASE):
    site = Path(site)
    return read_documents(lambda name, limit: read_limited(site / name, limit), root, verify, public_base)


def read_documents(fetch, root, verify, public_base=PUBLIC_BASE):
    """Verify one complete canonical v1 revision, on disk or on Pages."""
    actual = {}

    def signed(path, limit):
        data = fetch("v1/" + path, limit)
        sig = fetch("v1/" + path + ".sig", 200)
        listing_reviews.verify_catalog(data, sig, root, verify)
        obj = json.loads(data, object_pairs_hook=unique_key_pairs)
        if not isinstance(obj, dict) or type(obj.get("format")) is not int or obj["format"] != FORMAT:
            raise ValueError("unexpected catalog document format")
        actual[path] = data
        return obj

    index = signed("index.json", INDEX_BYTES)
    if type(index.get("max_game_package_bytes")) is not int or index["max_game_package_bytes"] != MAX_GAME_PACKAGE:
        raise ValueError("unsupported Store v1 catalog schema")
    rev, pages, total = index.get("revision"), index.get("pages"), index.get("total")
    if (not isinstance(rev, str) or not REVISION.fullmatch(rev) or
            type(pages) is not int or type(total) is not int or not 0 <= pages <= total <= MAX_GAMES or
            (pages == 0) != (total == 0) or total > pages * PAGE_GAMES):
        raise ValueError("invalid catalog index")
    date = date_string(index.get("date"))

    def scoped(path, limit):
        obj = signed(f"{rev}/{path}", limit)
        if obj.get("revision") != rev:
            raise ValueError("mixed catalog revisions")
        return obj

    system = scoped("system.json", SYSTEM_BYTES).get("games")
    if not isinstance(system, list) or len(system) > MAX_SYSTEM:
        raise ValueError("invalid system catalog")

    games, ids = [], set()
    for page in range(1, pages + 1):
        obj = scoped(f"pages/{page}.json", PAGE_BYTES)
        rows = obj.get("games")
        if type(obj.get("page")) is not int or obj["page"] != page or not isinstance(rows, list) or not 1 <= len(rows) <= PAGE_GAMES:
            raise ValueError("invalid catalog page")
        for row in rows:
            gid = row.get("id") if isinstance(row, dict) else None
            if not isinstance(gid, str) or not reviewed.ID.fullmatch(gid) or gid in ids or len(games) >= total:
                raise ValueError("invalid or duplicate catalog Game ID")
            ids.add(gid)
            detail = scoped(f"games/{gid}.json", DETAIL_BYTES).get("game")
            if not isinstance(detail, dict) or detail.get("id") != gid:
                raise ValueError("catalog detail Game ID mismatch")
            games.append(detail)
    if len(games) != total:
        raise ValueError("catalog total mismatch")

    # The canonical digest includes every record; matching all emitted bytes
    # additionally checks summary consistency and the exact page partition.
    catalog = dict(format=0, date=date, games=system + games)
    if documents(catalog, public_base) != actual:
        raise ValueError("catalog revision or summary does not match signed contents")
    return catalog
