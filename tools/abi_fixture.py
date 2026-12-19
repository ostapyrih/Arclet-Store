"""A minimal signed-shape ABI 1.0 package for the Store tests (no keys, no compiler)."""
import struct

import reviewed

MANIFEST_SIZE = 356
ONLINE, R3D = 12, 16


def package(game="test-game", sdk=(0, 2, 0), min_os=(0, 2, 0), floor=(0, 2, 0), abi=(1, 0), version=0x010000,
            permissions=0, sessions=False, interfaces=((1, True), (3, True)), fmt=1, signed=True):
    m = bytearray(MANIFEST_SIZE)
    struct.pack_into("<4sHHII3H3B3B", m, 0, b"ARCM", fmt, MANIFEST_SIZE, version, 0, *sdk, *min_os, *floor)
    m[28], m[29] = 3, 1                      # panels mono|color, canvas index4
    struct.pack_into("<HH", m, 30, 128, 64)  # smallest canvas
    table = list(interfaces) + ([(ONLINE, True)] if sessions else [])
    m[43] = len(table)
    struct.pack_into("<I", m, 52, permissions)
    for i, (ident, required) in enumerate(table):
        struct.pack_into("<HH", m, 72 + 4 * i, ident | (0x8000 if required else 0), 0x100)
    m[152:152 + len(game)] = game.encode()
    m[260:266] = b"Tester"
    head = reviewed.HEADER.size
    table_at = head + MANIFEST_SIZE
    code_at = table_at + reviewed.SEGMENT.size
    body = bytearray(reviewed.HEADER.pack(b"ACL0", 1, head, head, MANIFEST_SIZE, table_at, 1,
                                          0x53010403 if sessions else 0))
    body += m + reviewed.SEGMENT.pack(2, *abi, code_at, 4, 0, 0, 0, 0) + bytes(4)
    return bytes(body) + (b"ARSG" + bytes(68) if signed else b"")
