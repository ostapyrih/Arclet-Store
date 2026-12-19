"""Read the fixed ACMP record and project the package's own capability bits."""

import hashlib
import json
import struct

C_BYTES = 60
BUTTONS = ("up", "down", "left", "right", "a", "b", "x", "y", "l1", "r1", "l2", "r2", "start", "select", "l3", "r3")
FEATURES = ("audio", "net", "sd", "rumble", "local", "match", "server", "world", "sessions", "cloud-database", "cloud-files", "3d")
DISPLAYS = ("mono", "color")
# Keep in lockstep with Network; this is a payload contract, not compiler trust.
CURRENT_SDK = (0, 1, 6)
CURRENT_SDK_TEXT = ".".join(map(str, CURRENT_SDK))
CLOUD_FILES_SDK = (0, 1, 7)
RUNTIME_SDK = (0, 1, 8)
SESSIONS_SDK = (0, 1, 9)
FRAME_SDK = (0, 1, 10)  # the frame API: native ABI 0.2, Arclet OS 0.1.52 or newer
RENDER3D_SDK = (0, 1, 11)  # 3D through a render3d driver: native ABI 0.3, Arclet OS 0.1.54 or newer
RENDER3D_FIX_SDK = (0, 1, 12)  # packs 3D games; the same ABI and floor as 0.1.11
RENDER3D_SDKS = (RENDER3D_SDK, RENDER3D_FIX_SDK)
FILES_COMPATIBLE_SDKS = (CLOUD_FILES_SDK, RUNTIME_SDK, SESSIONS_SDK, FRAME_SDK, *RENDER3D_SDKS)
RENDER3D_BIT = 1 << 11
CLOUD_FILES_BIT = 1 << 10
CLOUD_FILES_FLOOR = (0, 1, 48)
CLOUD_DATABASE_BIT = 1 << 9
CLOUD_DATABASE_FLOOR = (0, 1, 43)
SDK_FLOOR, SDK_ABI = (0, 1, 36), (0, 1)
# SDK -> (OS floor, native ABI) where it differs from the defaults above.
SDK_RULES = {FRAME_SDK: ((0, 1, 52), (0, 2)), RENDER3D_SDK: ((0, 1, 54), (0, 3)),
             RENDER3D_FIX_SDK: ((0, 1, 54), (0, 3))}


def names(mask, labels):
    return [label for bit, label in enumerate(labels) if mask & (1 << bit)]


def read(blob, manifest, end, abi):
    """Return original body extent plus metadata, retaining legacy envelopes."""
    if blob[end:end + 4] != b"ACMP":
        raise ValueError(f"new releases require SDK {CURRENT_SDK_TEXT} compatibility metadata")
    if len(blob) < end + C_BYTES or struct.unpack_from("<HH", blob, end + 4) != (1, C_BYTES):
        raise ValueError("invalid build compatibility record")
    sdk = struct.unpack_from("<HHH", blob, end + 8)
    minimum = struct.unpack_from("<HHH", blob, end + 14)
    floor = struct.unpack_from("<HHH", blob, end + 20)
    flags, = struct.unpack_from("<H", blob, end + 26)
    if not any(sdk):
        raise ValueError("missing pinned SDK version")
    if not any(minimum) or max(minimum) > 255:
        raise ValueError("missing or invalid minimum Arclet OS version")
    if not any(floor) or max(floor) > 255 or floor > minimum or flags != int(minimum > floor):
        raise ValueError("invalid minimum Arclet OS version or compatibility floor")
    if sdk not in (CURRENT_SDK, *FILES_COMPATIBLE_SDKS):
        raise ValueError(f"new releases require Arclet SDK {CURRENT_SDK_TEXT}, 0.1.7, 0.1.8, 0.1.9, 0.1.10, 0.1.11 or 0.1.12")
    sdk_floor, sdk_abi = SDK_RULES.get(sdk, (SDK_FLOOR, SDK_ABI))
    if abi != sdk_abi:
        raise ValueError("package ABI does not match the pinned SDK version")
    if floor < sdk_floor:
        raise ValueError("minimum Arclet OS compatibility floor is too low for the pinned SDK version")
    if hashlib.sha256(blob[:end + 28]).digest() != blob[end + 28:end + C_BYTES]:
        raise ValueError("build compatibility does not match package bytes")
    display, a_req, a_use = struct.unpack_from("<BBB", blob, manifest + 13)
    b_req, b_use, f_req, f_use = struct.unpack_from("<IIII", blob, manifest + 16)
    if not display or display & ~3 or a_req not in (0, 2, 4) or b_req & ~0xffff or f_req & ~0xfff:
        raise ValueError("invalid required capabilities")
    if a_use < a_req or a_use not in (0, 2, 4) or b_use & ~0xffff or f_use & ~0xfff or b_req & ~b_use or f_req & ~f_use:
        raise ValueError("invalid optional capabilities")
    if f_use & CLOUD_DATABASE_BIT and floor < CLOUD_DATABASE_FLOOR:
        raise ValueError("Cloud Data Database requires Arclet OS 0.1.43 or newer")
    if f_use & RENDER3D_BIT and (sdk not in RENDER3D_SDKS or not display & 2):
        raise ValueError("3D requires SDK 0.1.11 or 0.1.12 and a colour display")
    if f_use & CLOUD_FILES_BIT and (sdk not in FILES_COMPATIBLE_SDKS or floor < CLOUD_FILES_FLOOR):
        raise ValueError("Cloud Data Files requires SDK 0.1.7 and Arclet OS 0.1.48 or newer")
    def version(parts):
        return ".".join(map(str, parts))
    def caps(buttons, features, axes):
        return {"buttons": names(buttons, BUTTONS), "features": names(features, FEATURES), "axes": axes}
    return end + C_BYTES, {
        "sdk_version": version(sdk), "min_system": version(minimum), "min_system_floor": version(floor),
        "display": names(display, DISPLAYS), "requires": caps(b_req, f_req, a_req),
        "uses": caps(b_use & ~b_req, f_use & ~f_req, a_use if a_use > a_req else 0),
    }


def require_review_match(expected, actual):
    # Avoid Python's bool == int coercion; an exactly frozen canonical object
    # (or absent metadata on both sides for an old review) is required.
    dumped = lambda v: json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if dumped(expected) != dumped(actual):
        raise ValueError("reviewed compatibility does not match the reviewed package")
