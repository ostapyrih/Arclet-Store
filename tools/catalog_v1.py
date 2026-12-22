"""Publish and verify revision-scoped signed catalog documents."""

import base64
import binascii
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit

import reviewed

PUBLIC_BASE = "https://ostapyrih.github.io/Arclet-Store/"
FORMAT = 1
SCHEMA = "arclet-store-v1"
PAGE_GAMES = 8
PAGE_BYTES = 8192
DETAIL_BYTES = SYSTEM_BYTES = 16384
INDEX_BYTES = 1024
MAX_GAMES = 4096
MAX_SYSTEM = 8
MAX_TARGETS = 8
SUMMARY_FIELDS = ("genre", "version", "min_system", "abi", "manifest",
                  "display", "requires", "icon_base64", "cover", "kind")


# What a console picks a driver by (Arclet os/kernel/loader/driver_pick.h): the interface it
# provides at a version, the hardware it needs and a priority. A record without them would
# be skipped by every console, so it is not published.
DRIVER_PROVIDES = {"render3d"}
DRIVER_HARDWARE = {"color-display", "mono-display", "psram", "sd", "speaker", "stereo", "piezo", "wifi", "gamepad"}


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


def targets(game, public_base):
    """{target: {url, size, sha512, build_sha512}}; system modules have no reviewed build."""
    rows = game.get("targets")
    if not isinstance(rows, dict) or not 1 <= len(rows) <= MAX_TARGETS:
        raise ValueError(f"{game['id']!r} needs one to {MAX_TARGETS} targets")
    fields = {"url", "size", "sha512"} | ({"build_sha512"} if "source_digest" in game else set())
    for target, entry in rows.items():
        if (not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,26}", target) or not isinstance(entry, dict) or set(entry) != fields
                or type(entry["size"]) is not int or not 0 < entry["size"] <= reviewed.MAX_PACKAGE + 200
                or any(not reviewed.HASH.fullmatch(str(entry[k])) for k in fields & {"sha512", "build_sha512"})):
            raise ValueError(f"invalid {target} package of {game['id']!r}")
    return {target: dict(entry, url=absolute_url(entry["url"], public_base)) for target, entry in rows.items()}


def normalized_records(records, public_base):
    seen = set()
    system, games = [], []
    for original in records:
        if not isinstance(original, dict):
            raise ValueError("invalid Store record")
        game = dict(original)
        gid = game.get("id")
        if not isinstance(gid, str) or not reviewed.ID.fullmatch(gid) or gid in seen:
            raise ValueError("invalid or duplicate Store Game ID")
        seen.add(gid)
        game["targets"] = targets(game, public_base)
        if "cover" in game:
            game["cover"] = absolute_url(game["cover"], public_base)
        if "screenshots" in game:
            if not isinstance(game["screenshots"], list) or len(game["screenshots"]) > 6:
                raise ValueError("invalid catalog screenshots")
            game["screenshots"] = [absolute_url(v, public_base) for v in game["screenshots"]]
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
            if (type(game.get("review_id")) is not int or game["review_id"] < 1
                    or not reviewed.HASH.fullmatch(str(game.get("source_digest")))):
                raise ValueError(f"{gid!r} has no approved release")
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
    row.update(id=game["id"], targets={t: {"size": p["size"]} for t, p in game["targets"].items()},
               name=localized(game, "name", 96), description=localized(game, "description", 128))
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


def documents(date, system, games, public_base=PUBLIC_BASE):
    system, games = normalized_records([*system, *games], public_base)
    canonical = wire(dict(format=FORMAT, schema=SCHEMA, date=date, system=system, games=games))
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
    outputs["index.json"] = bounded(dict(header, schema=SCHEMA, date=date, pages=page if chunk else 0, total=len(games)), INDEX_BYTES, "index")
    return outputs


def write(site, date, system, games, sign, public_base=PUBLIC_BASE):
    """sign(bytes) returns the certificate and signature stored beside each document."""
    for path, data in documents(date, system, games, public_base).items():
        dest = Path(site, "v1", path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        dest.with_suffix(".json.sig").write_bytes(sign(data))
