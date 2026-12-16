"""Category publishing tests independent of the Arclet SDK and compilers."""

import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

import reviewed


class Categories(unittest.TestCase):
    def test_full_build_category_and_package(self):
        game = "tiny"
        manifest = bytearray(256)
        manifest[:8] = b"ARCM\0\0\0\1"
        struct.pack_into("<I", manifest, 8, 0x010000)
        manifest[48:52] = game.encode()
        table = reviewed.HEADER.size + len(manifest)
        start = table + reviewed.SEGMENT.size
        header = reviewed.HEADER.pack(b"ACL0", 0, reviewed.HEADER.size, reviewed.HEADER.size,
                                      len(manifest), table, 1, 0)
        segment = reviewed.SEGMENT.pack(2, 0, 1, start, 4, 0, 0, 0, 0)
        manifest[13] = 3
        body = header + manifest + segment + b"code"
        body += struct.pack("<4sHH10H", b"ACMP", 1, 60, 0, 1, 3, 0, 1, 36, 0, 1, 36, 0)
        body += hashlib.sha256(body).digest()
        original_signed = body + b"ARSG" + bytes(68)
        digest = hashlib.sha512(original_signed).hexdigest()
        record = dict(id=1, game=game, sha512=digest, title="Tiny", description="",
                      compatibility=reviewed.checked_body(original_signed, game)[3])
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            private = root / "private"
            upload = private / "builds" / game / (digest + ".arc")
            upload.parent.mkdir(parents=True)
            upload.write_bytes(original_signed)
            for i, genre in enumerate(("platformer", None)):
                with self.subTest(genre=genre):
                    folder = root / str(i)
                    folder.mkdir()
                    snapshot = dict(record, genre=genre) if genre is not None else record
                    original = (root, dict(author="", version="0.9.9", genre="arcade"))
                    (listing, package), _ = reviewed.materialize(snapshot, private, folder, None, None,
                                                                 lambda *_: b"signature", original=original)
                    self.assertEqual(json.loads((listing / "game.json").read_text())["genre"], genre or "arcade")
                    self.assertEqual(package.read_bytes(), body + b"signature")
            with self.assertRaisesRegex(ValueError, "category"):
                reviewed.materialize(dict(record, genre="unlisted"), private, root, None, None, lambda *_: b"")

    def test_seed_only_unclassified_known_releases(self):
        catalog = {"games": [
            {"id": "microcity", "genre": ""}, {"id": "tinydungeon"},
            {"id": "ardubreakout", "genre": "arcade"}, {"id": "arduventure", "genre": "rpg"},
            {"id": "system", "genre": "system", "kind": "system"},
        ]}
        reviewed.seed_legacy_genres(catalog)
        self.assertEqual([x.get("genre") for x in catalog["games"]],
                         ["simulation", "rpg", "arcade", "rpg", "system"])
        catalog["games"][0]["genre"] = "strategy"
        reviewed.seed_legacy_genres(catalog)
        self.assertEqual(catalog["games"][0]["genre"], "strategy")
