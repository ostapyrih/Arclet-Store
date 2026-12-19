"""Read an ABI 1.0 package's signed manifest: what the catalog and the review record repeat.

The console admits a catalog entry by the package's own manifest bytes (Arclet
os/kernel/loader/fit.h), so the catalog carries them as hex; nothing here is guessed
from game.json. Keep SUPPORTED_SDKS in lockstep with Network's developer_compatibility.go.
"""

import json
import struct

MANIFEST_SIZE = 356
HEAD = struct.Struct("<IHHII3H3B3B")  # magic .. os_floor
ID_AT, AUTHOR_AT = 152, 260
INTERFACES_AT, MAX_INTERFACES, REQUIRED = 72, 20, 0x8000
ONLINE = 12
PERMISSIONS = ("net", "cloud-database", "cloud-files")  # ArcManifest.permissions bits
ABI = (1, 0)
OS_FLOOR = (0, 2, 0)
SUPPORTED_SDKS = ((0, 2, 0),)
CURRENT_SDK_TEXT = ".".join(map(str, SUPPORTED_SDKS[-1]))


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
    if abi != ABI:
        raise ValueError(f"package ABI {version(abi)} is not {version(ABI)}: rebuild with Arclet SDK {CURRENT_SDK_TEXT}")
    if sdk not in SUPPORTED_SDKS:
        raise ValueError(f"new releases require Arclet SDK {', '.join(map(version, SUPPORTED_SDKS))}")
    if floor < OS_FLOOR or minimum < floor:
        raise ValueError("invalid minimum Arclet OS version or compatibility floor")
    interfaces(blob, manifest)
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
