"""Read an ABI 1.0 package's signed manifest: what the catalog and the review record repeat.

The console admits a catalog entry by the package's own manifest bytes (Arclet
os/kernel/loader/fit.h), so the catalog carries them as hex; nothing here is guessed
from game.json. Admission policy comes from the SDK's generated contract.
"""

import json
import struct

import game_admission

MANIFEST_SIZE = 356
HEAD = struct.Struct("<IHHII3H3B3B")  # magic .. os_floor
ID_AT, AUTHOR_AT = 152, 260
INTERFACES_AT, MAX_INTERFACES, REQUIRED = 72, 20, 0x8000
ONLINE = 12
PERMISSIONS = ("net", "cloud-database", "cloud-files")  # ArcManifest.permissions bits
CURRENT_SDK_TEXT = game_admission.CURRENT_SDK


def version(parts):
    return ".".join(map(str, parts))


def interfaces(blob, manifest):
    count = blob[manifest + 43]
    if count > MAX_INTERFACES:
        raise ValueError("invalid interface list")
    return [struct.unpack_from("<HH", blob, manifest + INTERFACES_AT + 4 * i) for i in range(count)]


def lists(blob, manifest, interface):
    return any(ident & ~REQUIRED == interface for ident, _ in interfaces(blob, manifest))


def read(blob, manifest, end, abi):
    """(end of the signed body, the canonical compatibility record) for a package."""
    if len(blob) < manifest + MANIFEST_SIZE:
        raise ValueError("truncated manifest")
    magic, fmt, size, _, kind, *rest = HEAD.unpack_from(blob, manifest)
    sdk, minimum, floor = tuple(rest[0:3]), tuple(rest[3:6]), tuple(rest[6:9])
    if magic != 0x4D435241 or fmt != 1 or size != MANIFEST_SIZE:
        raise ValueError(f"not an ABI 1.0 package: rebuild with Arclet SDK {CURRENT_SDK_TEXT}")
    required = [(ident & ~REQUIRED, v) for ident, v in interfaces(blob, manifest) if ident & REQUIRED]
    game_admission.check(version(sdk), abi, minimum, floor, required)
    return end, {
        "sdk_version": version(sdk), "min_system": version(minimum), "min_system_floor": version(floor),
        "permissions": [name for bit, name in enumerate(PERMISSIONS)
                        if struct.unpack_from("<I", blob, manifest + 52)[0] & (1 << bit)],
        "manifest": blob[manifest:manifest + MANIFEST_SIZE].hex(),
    }


def require_review_match(expected, actual):
    # Avoid Python's bool == int coercion; an exactly frozen canonical object
    # (or absent metadata on both sides for an old review) is required.
    dumped = lambda v: json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if dumped(expected) != dumped(actual):
        raise ValueError("reviewed compatibility does not match the reviewed package")
