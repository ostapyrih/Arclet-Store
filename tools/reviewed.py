"""Materialize and sign the exact builds approved in the Developer Console."""

from contextlib import contextmanager, nullcontext
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import struct
import tempfile


import build_compatibility
from file_signature import sign_file
from package_limits import GITHUB_BLOB_BYTES, MAX_ARC_BYTES, git_source_limit

GIT_SOURCE_MAX = GITHUB_BLOB_BYTES

ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,26}")
HASH = re.compile(r"[a-f0-9]{128}")
ASSET = re.compile(r"([a-f0-9]{128})\.(png|jpeg)")
SCREENSHOT_GLOB = "screen[1-6].*"
ASSET_SLOTS = {"cover", "icon"} | {f"screen{i}" for i in range(1, 7)}
HEADER = struct.Struct("<4sHH5I")
SEGMENT = struct.Struct("<B3xHH6I")


# The slugs accepted by the Network Developer Console. Catalog labels are
# localized by the storefront; the review stores the stable slug.
GENRES = frozenset({
    "action", "adventure", "arcade", "puzzle", "platformer", "rpg",
    "racing", "simulation", "sports", "strategy", "other",
})
LEGACY_GENRES = {"microcity": "simulation", "tinydungeon": "rpg"}


def review_genre(record):
    if "genre" not in record:
        return None  # frozen records from before categories were required
    genre = record["genre"]
    if not isinstance(genre, str) or genre not in GENRES:
        raise ValueError("invalid reviewed Store category")
    return genre


def seed_legacy_genres(catalog):
    # Do not edit frozen review records or overwrite an explicitly selected
    # category. This also handles listing-only runs from an older Pages artifact.
    for game in catalog["games"]:
        if game.get("kind", "game") == "game" and not game.get("genre") and game["id"] in LEGACY_GENRES:
            game["genre"] = LEGACY_GENRES[game["id"]]


def checked_layout(blob, game, *, require_streamed=False):
    if len(blob) < HEADER.size:
        raise ValueError("truncated package header")
    magic, fmt, header, off, size, table, count, reserved = HEADER.unpack_from(blob)
    end = table + count * SEGMENT.size
    if magic != b"ACL0" or fmt != 1:
        raise ValueError(f"not an ABI 1.0 package: rebuild with Arclet SDK {build_compatibility.CURRENT_SDK_TEXT}")
    if (header != HEADER.size or off != header or size != build_compatibility.MANIFEST_SIZE
            or table != off + size or not 1 <= count <= 4 or end > len(blob)):
        raise ValueError("invalid package layout")
    gid = blob[off + build_compatibility.ID_AT:off + build_compatibility.ID_AT + 28].rstrip(b"\0")
    if blob[off:off+4] != b"ARCM" or gid != game.encode() or struct.unpack_from("<I", blob, off + 12)[0] != 0:
        raise ValueError("expected an ordinary game with the reviewed Game ID")
    version, = struct.unpack_from("<I", blob, off + 8)
    if not 1 <= version <= 0xFFFFFF:
        raise ValueError("package needs a nonzero release version")
    seen = set()
    native_abis = set()
    resource_bytes = 0
    for i in range(count):
        segment = table + i*SEGMENT.size
        arch, major, minor, start, text, data, bss, entry, relocs = SEGMENT.unpack_from(blob, segment)
        if arch in seen or start != end or not text:
            raise ValueError("invalid segment")
        seen.add(arch)
        end = (start + text + data + 4*relocs + 3) & ~3
        if end > len(blob):
            raise ValueError("truncated segment")
        if require_streamed and blob[segment+1:segment+3] != b"\0\0":
            raise ValueError("invalid archived build segment flags")
        if arch == 128:
            if require_streamed and blob[segment+3]:
                raise ValueError("invalid archived build WASM flags")
            if text > 65536 or text < 8 or data or bss or entry or relocs or blob[start:start+8] != b"\0asm\1\0\0\0":
                raise ValueError("invalid WASM segment")
        elif arch in {1, 2, 3}:
            native_abis.add((major, minor))
            if entry >= text:
                raise ValueError("invalid native entry point")
            if require_streamed:
                at = start + text
                if (blob[segment+3] != 3 or text & 3 or data + bss + 4 > 0xFFFFFFFF
                        or data < 16 or blob[at:at+4] != b"XIP2"):
                    raise ValueError("archived build requires streamed native resources (XIP2)")
                writable, resources, ram_offset = struct.unpack_from("<III", blob, at+4)
                if (not 0 < resources <= ram_offset-16 or ram_offset > writable or writable > data
                        or ram_offset & 15 or writable & 7):
                    raise ValueError("invalid archived build streamed-resource bounds")
                resource_bytes += resources
        else:
            raise ValueError("unknown architecture")
    if require_streamed and resource_bytes < len(blob) - git_source_limit(GIT_SOURCE_MAX):
        raise ValueError("archived build bytes above the Git limit must be declared streamed resources")
    sessions = build_compatibility.lists(blob, off, build_compatibility.ONLINE) and bool(reserved)
    if sessions or reserved:
        if (not sessions or reserved & 0xffff00f0 != 0x53010000 or not 1 <= (reserved >> 8 & 255) <= 32
                or not reserved & 6 or bool(reserved & 4) != (128 in seen) or reserved & 8 and 128 not in seen):
            raise ValueError("invalid sessions policy, rebuild with the current SDK")
    if len(native_abis) != 1:
        raise ValueError("invalid native package ABI")
    end, compatibility = build_compatibility.read(blob, off, end, next(iter(native_abis)))
    trailer = blob[end:] if 0 <= len(blob) - end <= 200 else b"invalid"
    if not (
        not trailer and compatibility is None or len(trailer) == 72 and trailer[:4] == b"ARSG"
        or len(trailer) == 200 and trailer[:4] == b"ARCC" and trailer[128:132] == b"ARSG"
    ):
        raise ValueError("invalid package signature envelope")
    author = blob[off + build_compatibility.AUTHOR_AT:off + build_compatibility.AUTHOR_AT + 32].rstrip(b"\0").decode()
    return end, (version >> 16, version >> 8 & 255, version & 255), author, compatibility


def checked_body(blob, game, *, require_streamed=False):
    """Fixture/API helper; production publishing uses the offsets without copying bytes."""
    end, version, author, compatibility = checked_layout(blob, game, require_streamed=require_streamed)
    return blob[:end], version, author, compatibility


@contextmanager
def package_file(private, game, digest, source_file=None, *, scratch=None):
    if not ID.fullmatch(game) or not HASH.fullmatch(digest):
        raise ValueError("invalid build reference")
    file = source_file if source_file is not None else private / "builds" / game / (digest + ".arc")
    limit = git_source_limit(GIT_SOURCE_MAX) if source_file is None else MAX_ARC_BYTES
    with file.open("rb") as source, tempfile.TemporaryFile(dir=scratch) as staged:
        size = os.fstat(source.fileno()).st_size
        if not 0 < size <= limit:
            raise ValueError(f"{game!r} reviewed source exceeds its provider or ARC wire size")
        # Validate and sign an immutable staging copy, never re-read the
        # mutable checkout after its approved digest has been checked.
        checksum = hashlib.sha512()
        left = size
        while left:
            block = source.read(min(left, 256 << 10))
            if not block:
                raise ValueError("build hash mismatch")
            checksum.update(block)
            staged.write(block)
            left -= len(block)
        if source.read(1) or checksum.hexdigest() != digest:
            raise ValueError("build hash mismatch")
        staged.flush()
        with mmap.mmap(staged.fileno(), 0, access=mmap.ACCESS_READ) as blob:
            yield blob


def materialize(record, private, work, key, cert, original=None, published=None, *, source_file=None):
    game, digest = record["game"], record["sha512"]
    if not ID.fullmatch(game) or not HASH.fullmatch(digest) or type(record["id"]) is not int or record["id"] < 1:
        raise ValueError("invalid release request")
    title_en, description_en = record.get("title_en", ""), record.get("description_en", "")
    if (not (title_en or record["title"]) or len(record["title"].encode()) > 96
            or len(record["description"].encode()) > 4000):
        raise ValueError("invalid reviewed metadata")
    if len(title_en.encode()) > 96 or len(description_en.encode()) > 4000:
        raise ValueError("invalid reviewed translations")
    genre = review_genre(record)
    folder = work / game
    package = folder / (game + ".arc")
    certificate = Path(cert).read_bytes() if cert else b""
    with package_file(private, game, digest, source_file, scratch=work) as blob:
        end, version, author, compatibility = checked_layout(blob, game, require_streamed=source_file is not None)
        build_compatibility.require_review_match(record.get("compatibility"), compatibility)
        if end + len(certificate) + 72 > MAX_ARC_BYTES:
            raise ValueError(f"{game!r} final signed package exceeds ARC wire size")
        flags = HEADER.unpack_from(blob)[-1]
        folder.mkdir()
        with memoryview(blob) as data, package.open("wb") as target:
            for start in range(0, end, 256 << 10):
                target.write(data[start : min(start + (256 << 10), end)])
            target.write(certificate)
    meta = {"id": game, "name": {"en": title_en or record["title"], "uk": record["title"] or title_en}}
    if original:
        _, existing = original
        if existing.get("kind", "game") != "game" or author != existing.get("author", ""):
            raise ValueError("existing Store attribution or app type does not match")
        previous_version = published["version"] if published else existing["version"]
        if version <= tuple(map(int, previous_version.split("."))):
            raise ValueError("release must increase the Store version")
        meta = dict(existing, name=meta["name"])
        # The reviewed upload supplies the complete game; old per-arch files
        # belong to the previous version and must not be carried forward.
        meta.pop("per_arch_download", None)
        # A reviewed listing owns its cover and icon; an empty slot removes it.
        meta.pop("cover", None)
        meta.pop("icon", None)
    if compatibility is not None:
        meta["min_system"] = compatibility["min_system"]
    if genre is not None:
        meta["genre"] = genre
    if description_en or record["description"]:
        descriptions = dict(meta.get("description", {}))
        for lang, text in (("uk", record["description"]), ("en", description_en)):
            if text:
                descriptions[lang] = text
        descriptions.setdefault("uk", description_en)
        descriptions.setdefault("en", record["description"])
        meta["description"] = descriptions
    assets = record.get("assets", {})
    if not isinstance(assets, dict) or set(assets) - ASSET_SLOTS:
        raise ValueError("invalid Store image slots")
    for slot, name in sorted(assets.items()):
        match = ASSET.fullmatch(name)
        if not match:
            raise ValueError("invalid Store image reference")
        source = private / "assets" / game / name
        if not 1 <= source.stat().st_size <= 1024 * 1024:
            raise ValueError("image outside allowed size")
        data = source.read_bytes()
        if hashlib.sha512(data).hexdigest() != match[1]:
            raise ValueError("reviewed image hash mismatch")
        filename = f"{slot}.{match[2]}"
        (folder / filename).write_bytes(data)
        if slot == "cover":
            meta["cover"] = filename
        elif slot == "icon":
            meta["icon"] = filename
    meta.pop("sessions", None)
    if flags:
        meta.pop("world", None)
        meta["sessions"] = dict(max_players=flags >> 8 & 255, player_create=bool(flags & 1),
                                relay=bool(flags & 2), wasm=bool(flags & 4))
    signature = sign_file(package, key)
    if len(signature) != 72:
        raise ValueError("invalid Store signature length")
    with package.open("ab") as target:
        target.write(signature)
    (folder / "game.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return (folder, package), version


def annotate_catalog_game(game, record):
    game.update(build_sha512=record["sha512"], review_id=record["id"])
    if compatibility := record.get("compatibility"):
        # materialize matched the frozen record against the exact .arc digest.
        if game.get("min_system") != compatibility["min_system"]:
            raise ValueError("catalog minimum OS differs from the verified build")
        game["compatibility"] = compatibility


def matches_public_review(record, row):
    return (row is not None and row.get("kind") != "system"
            and record.get("game") == row.get("id")
            and record.get("id") == row.get("review_id")
            and record.get("sha512") == row.get("build_sha512")
            and record.get("compatibility") == row.get("compatibility"))


def prepare(registry, source, published, args, work, frozen=None, *, archived_source=None):
    entries = json.loads(registry.read_text()) if registry.exists() else {}
    current = json.loads(os.environ.get("REVIEWED_RELEASE") or "null")
    frozen = frozen or {}
    if current:
        game = current["game"]
        previous = entries.get(game)
        if previous and previous["id"] > current["id"]:
            raise ValueError("release has been superseded")
        if previous and previous["id"] == current["id"] and previous != current:
            raise ValueError("review snapshot changed during retry")
        if matches_public_review(current, frozen.get(game)) and previous != current:
            raise ValueError("a retry must match the frozen review registry")
        entries[game] = current
    output = {}
    for game, record in entries.items():
        if record["game"] != game:
            raise ValueError("registry Game ID mismatch")
        if matches_public_review(record, frozen.get(game)):
            continue  # reuse signed bytes; do not read or re-sign this private artifact
        if not current or current != record:
            raise ValueError("a reviewed release is missing from signed Pages; recover it or dispatch its review explicitly")
        if not args.builds:
            raise ValueError("private build checkout is required")
        prepared = archived_source.stage(record, work) if archived_source else nullcontext()
        with prepared as source_file:
            output[game], version = materialize(
                record, Path(args.builds), work, args.key, args.cert,
                source.get(game), frozen.get(game), source_file=source_file)
        if game in frozen and version <= tuple(map(int, frozen[game]["version"].split("."))):
            raise ValueError("release must increase the Store version")
    for game, release in published.items():
        # Bootstrap records are also existing games, never future SDK inputs.
        if game not in output and (game not in frozen or
                (game not in entries and frozen[game]["version"] != release["version"])):
            raise ValueError("a bundled published release is missing from signed Pages")
    return entries, output
