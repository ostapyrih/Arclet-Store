"""Exercise Store signing from an immutable, reviewed package, without credentials."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

import reviewed


def fixture():
    body = bytearray(320)
    reviewed.HEADER.pack_into(body, 0, b"ACL0", 0, 28, 28, 256, 284, 1, 0)
    struct.pack_into("<4sHHIBBBBIIII", body, 28, b"ARCM", 0, 256, 0x010000, 1, 3, 2, 4,
                     16, 48, 1, 3)
    body[76:85] = b"test-game"
    reviewed.SEGMENT.pack_into(body, 284, 2, 0, 1, 316, 4, 0, 0, 0, 0)
    body += struct.pack("<4sHH10H", b"ACMP", 1, 60, 0, 1, 2, 0, 1, 37, 0, 1, 36, 1)
    body += hashlib.sha256(body).digest()
    return bytes(body) + b"ARSG" + bytes(68)


expected = dict(
    sdk_version="0.1.2", min_system="0.1.37", min_system_floor="0.1.36", display=["mono", "color"],
    requires=dict(buttons=["a"], features=["audio"], axes=2), uses=dict(buttons=["b"], features=["net"], axes=4),
)


class StoreBuildCompatibility(unittest.TestCase):
    def test_signed_review_preserves_report_and_payload(self):
        blob = fixture()
        frozen_body, version, _, metadata = reviewed.checked_body(blob, "test-game")
        self.assertEqual(metadata, expected)
        self.assertEqual(version, (1, 0, 0))
        self.assertEqual(frozen_body, blob[:-72])
        digest = hashlib.sha512(blob).hexdigest()
        record = dict(id=19, game="test-game", sha512=digest, title="Example", description="", compatibility=expected)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "builds" / "test-game" / (digest + ".arc")
            path.parent.mkdir(parents=True)
            path.write_bytes(blob)
            def sign(body, _key):
                self.assertEqual(body, frozen_body)
                return b"ARSG" + b"S" * 68
            (folder, package), _ = reviewed.materialize(record, root, root, None, None, sign)
            self.assertEqual(json.loads((folder / "game.json").read_text())["min_system"], "0.1.37")
            self.assertEqual(reviewed.checked_body(package.read_bytes(), "test-game")[3], expected)
            game = {"min_system": "0.1.37"}
            reviewed.annotate_catalog_game(game, record)
            self.assertEqual(game["build_sha512"], digest)
            self.assertEqual(game["compatibility"], expected)
            with self.assertRaisesRegex(ValueError, "catalog minimum OS differs"):
                reviewed.annotate_catalog_game({"min_system": "0.0.0"}, record)
            with self.assertRaisesRegex(ValueError, "does not match the reviewed package"):
                reviewed.materialize(dict(record, compatibility=None), root, root, None, None, sign)
            with self.assertRaisesRegex(ValueError, "does not match the reviewed package"):
                reviewed.materialize(dict(record, compatibility=dict(expected, min_system="0.1.99")), root, root, None, None, sign)
            path.write_bytes(fixture()[:-1])
            with self.assertRaisesRegex(ValueError, "build hash mismatch"):
                reviewed.materialize(record, root, root, None, None, sign)

    def test_legacy_and_tamper(self):
        blob = fixture()
        legacy = blob[:320] + blob[-72:]
        self.assertIsNone(reviewed.checked_body(legacy, "test-game")[3])
        for bad in (blob[:-72], blob[:324], blob + b"extra", blob[:316] + b"X" + blob[317:]):
            with self.assertRaises(ValueError):
                reviewed.checked_body(bad, "test-game")


if __name__ == "__main__":
    unittest.main()
