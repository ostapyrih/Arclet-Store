"""Turn approved Developer Console snapshots into signed packages and catalog records.

A release record names one exact build for every console target; a listing record
changes only text and images. Nothing here compiles or runs third-party code.
"""
import hashlib
import json
from pathlib import Path
import re
import struct

ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,26}")
HASH = re.compile(r"[a-f0-9]{128}")
ASSET = re.compile(r"([a-f0-9]{128})\.(png|jpeg)")
SCREENS = [f"screen{i}" for i in range(1, 7)]
SLOTS = {"cover", "icon", *SCREENS}
MAX_IMAGE = 1 << 20
MAX_PACKAGE = 100 << 20  # what the private build repository can hold
# The slugs accepted by the Developer Console. The storefront localizes them.
GENRES = frozenset({"action", "adventure", "arcade", "puzzle", "platformer", "rpg",
                    "racing", "simulation", "sports", "strategy", "other"})
TARGETS = {"esp32": 1, "esp32s3": 2}  # the package's architecture number
WASM = 128
HEADER = struct.Struct("<4sHH5I")
SEGMENT = struct.Struct("<B3xHH6I")
MANIFEST_BYTES = 356
ID_AT = 152


def check_record(record, kind):
    """The fields both kinds share. Network wrote them; a mistake there must stop here."""
    texts = (("title", 96), ("title_en", 96), ("description", 4000), ("description_en", 4000))
    if (not isinstance(record, dict) or not isinstance(record.get("game"), str) or not ID.fullmatch(record["game"])
            or type(record.get("id")) is not int or record["id"] < 1
            or any(not isinstance(record.get(k, ""), str) or "\0" in record.get(k, "")
                   or len(record.get(k, "").encode()) > limit for k, limit in texts)
            or not (record.get("title") or record.get("title_en")) or record.get("genre") not in GENRES):
        raise ValueError(f"invalid {kind} review")
    assets = record.get("assets", {})
    if (not isinstance(assets, dict) or set(assets) - SLOTS
            or any(not isinstance(v, str) or not ASSET.fullmatch(v) for v in assets.values())):
        raise ValueError(f"invalid {kind} images")
    screens = [assets[s] for s in SCREENS if s in assets]
    if screens and (len(screens) < 2 or len(set(screens)) != len(screens)):
        raise ValueError(f"a {kind} needs two to six distinct screenshots")
    return record


def check_release(record):
    check_record(record, "release")
    builds = record.get("builds")
    if (not isinstance(record.get("source_digest"), str) or not HASH.fullmatch(record["source_digest"])
            or type(record.get("version")) is not int or not 0 < record["version"] <= 0xFFFFFF
            or not isinstance(record.get("publisher"), str) or not record["publisher"]
            or not isinstance(builds, dict) or not builds or set(builds) - set(TARGETS)
            or any(not isinstance(b, dict) or not HASH.fullmatch(str(b.get("sha512"))) for b in builds.values())):
        raise ValueError("invalid release review")
    return record


def check_listing(record):
    check_record(record, "listing")
    removed = record.get("removed_assets", [])
    if record.get("kind") != "listing" or not isinstance(removed, list) or set(removed) - {"cover", "icon"}:
        raise ValueError("invalid listing review")
    return record


def load(path, check):
    records = json.loads(Path(path).read_text(encoding="utf-8"))
    for game, record in records.items():
        if check(record)["game"] != game:
            raise ValueError(f"{path}: {game} holds another game's review")
    return records


def save(path, records):
    Path(path).write_text(json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def accept(records, record):
    """Add one approval. A retry must be identical; an older approval never returns."""
    previous = records.get(record["game"])
    if previous and (previous["id"] > record["id"] or previous["id"] == record["id"] and previous != record):
        raise ValueError("the review was superseded or changed during a retry")
    return dict(records, **{record["game"]: record})


def accept_release(records, record):
    previous = records.get(check_release(record)["game"])
    if previous and previous["id"] != record["id"] and previous["version"] >= record["version"]:
        raise ValueError("a release must raise the Store version")
    return accept(records, record)


def accept_listing(records, releases, record):
    game = check_listing(record)["game"]
    release = releases.get(game)
    if not release or release["id"] >= record["id"]:
        raise ValueError("the listing is older than the published release or has none")
    previous = records.get(game)
    if previous and release["id"] < previous["id"] < record["id"]:
        # Slots the author did not touch keep the images of the listing before.
        removed = list(record.get("removed_assets", []))
        assets = dict(record.get("assets", {}))
        old = previous.get("assets", {})
        for slot in ("cover", "icon"):
            if slot not in assets and slot not in removed:
                if slot in old:
                    assets[slot] = old[slot]
                elif slot in previous.get("removed_assets", []):
                    removed.append(slot)
        if not any(s in assets for s in SCREENS):
            assets.update({s: old[s] for s in SCREENS if s in old})
        record = dict(record, assets=assets, removed_assets=removed)
    elif previous and previous["id"] == record["id"]:
        same = {k: v for k, v in previous.items() if k not in ("assets", "removed_assets")}
        if same != {k: v for k, v in record.items() if k not in ("assets", "removed_assets")}:
            raise ValueError("the review changed during a retry")
        return records
    return accept(records, record)


def signed_body(blob, record, target):
    """The unsigned part of the exact approved package, checked against its release."""
    try:
        magic, fmt, header, manifest, manifest_size, table, count, _ = HEADER.unpack_from(blob)
        version, = struct.unpack_from("<I", blob, manifest + 8)
        kind, = struct.unpack_from("<I", blob, manifest + 12)
        gid = blob[manifest + ID_AT:manifest + ID_AT + 28].rstrip(b"\0").decode()
        segments = [SEGMENT.unpack_from(blob, table + i * SEGMENT.size) for i in range(count)] if 0 < count <= 4 else []
    except (struct.error, UnicodeDecodeError) as error:
        raise ValueError("truncated package") from error
    if (magic != b"ACL0" or fmt != 1 or header != HEADER.size or manifest != header or manifest_size != MANIFEST_BYTES
            or table != manifest + manifest_size or blob[manifest:manifest + 4] != b"ARCM" or not segments):
        raise ValueError("not an ABI 1.0 game package")
    if (gid, kind, version) != (record["game"], 0, record["version"]):
        raise ValueError("the package is for another game, version or kind")
    if [s[0] for s in segments if s[0] != WASM] != [TARGETS[target]]:
        raise ValueError(f"the package is not built for {target} alone")
    manifest_hex = blob[manifest:manifest + manifest_size].hex()
    if record["builds"][target].get("compatibility", {}).get("manifest") != manifest_hex:
        raise ValueError("the package manifest is not the reviewed one")
    end = table + count * SEGMENT.size
    for _, _, _, start, text, data, _, _, relocs in segments:
        if start != end or not text:
            raise ValueError("invalid package segments")
        end = (start + text + data + 4 * relocs + 3) & ~3
    trailer = blob[end:]
    if not (len(trailer) == 72 and trailer[:4] == b"ARSG" or len(trailer) == 200 and trailer[:4] == b"ARCC"):
        raise ValueError("invalid package signature envelope")
    return blob[:end]


def image(private, game, name):
    data = (private / "assets" / game / name).read_bytes()
    if not 0 < len(data) <= MAX_IMAGE or hashlib.sha512(data).hexdigest() != ASSET.fullmatch(name)[1]:
        raise ValueError("a reviewed image is damaged")
    return data


def materialize(record, private, folder, sign, certificate):
    """Write one release as a game folder: game.json, images and a signed package per target."""
    folder.mkdir(parents=True)
    packages = {}
    for target, build in sorted(record["builds"].items()):
        blob = (private / "builds" / record["game"] / (build["sha512"] + ".arc")).read_bytes()
        if len(blob) > MAX_PACKAGE or hashlib.sha512(blob).hexdigest() != build["sha512"]:
            raise ValueError("a reviewed build is damaged")
        body = signed_body(blob, record, target) + certificate
        packages[target] = folder / f"{target}.arc"
        packages[target].write_bytes(body + sign(body))
    title, title_en = record.get("title", ""), record.get("title_en", "")
    text, text_en = record.get("description", ""), record.get("description_en", "")
    meta = {"id": record["game"], "genre": record["genre"],
            "name": {"en": title_en or title, "uk": title or title_en},
            "description": {"en": text_en or text, "uk": text or text_en}}
    for slot, name in record.get("assets", {}).items():
        filename = f"{slot}.{ASSET.fullmatch(name)[2]}"
        (folder / filename).write_bytes(image(private, record["game"], name))
        if slot in ("cover", "icon"):
            meta[slot] = filename
    (folder / "game.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return packages


def describe(row, record):
    """Bind the catalog row to the review it came from."""
    row.update(source_digest=record["source_digest"], review_id=record["id"], publisher=record["publisher"])
    for target, entry in row["targets"].items():
        entry["build_sha512"] = record["builds"][target]["sha512"]
    if row.get("min_system") != record["builds"][next(iter(row["targets"]))]["compatibility"].get("min_system"):
        raise ValueError("the catalog minimum OS differs from the reviewed build")


def apply_listing(row, record, private, site, prefix, encode_icon):
    """Replace text and images approved after the release."""
    game = record["game"]
    folder = Path("games") / game / f"listing-{record['id']}"
    assets = record.get("assets", {})
    urls = {}
    for slot, name in assets.items():
        data = image(private, game, name)
        if slot == "icon":
            row["icon_base64"] = encode_icon(private / "assets" / game / name)
            continue
        relative = folder / f"{slot}.{ASSET.fullmatch(name)[2]}"
        (site / relative).parent.mkdir(parents=True, exist_ok=True)
        (site / relative).write_bytes(data)
        urls[slot] = prefix + relative.as_posix()
    title, title_en = record.get("title", ""), record.get("title_en", "")
    text, text_en = record.get("description", ""), record.get("description_en", "")
    row.update(name={"en": title_en or title, "uk": title or title_en}, genre=record["genre"],
               description={"en": text_en or text, "uk": text or text_en}, listing_review_id=record["id"])
    for slot, key in (("cover", "cover"), ("icon", "icon_base64")):
        if slot in record.get("removed_assets", []):
            row.pop(key, None)
    if "cover" in urls:
        row["cover"] = urls["cover"]
    if screens := [urls[s] for s in SCREENS if s in urls]:
        row["screenshots"] = screens
