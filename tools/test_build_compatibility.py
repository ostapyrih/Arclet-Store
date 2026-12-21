"""Exercise Store signing from an immutable, reviewed ABI 1.0 package, without credentials."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from abi_fixture import package
import reviewed


class StoreBuildCompatibility(unittest.TestCase):
    def test_signed_review_preserves_report_and_payload(self):
        blob = package(min_os=(0, 2, 1))
        frozen_body, version, _, facts = reviewed.checked_body(blob, "test-game")
        self.assertEqual((facts["sdk_version"], facts["min_system"], facts["min_system_floor"]),
                         ("0.2.0", "0.2.1", "0.2.0"))
        self.assertEqual(facts["permissions"], [])
        self.assertEqual(bytes.fromhex(facts["manifest"]), blob[28:28 + 356])
        self.assertEqual(version, (1, 0, 0))
        self.assertEqual(frozen_body, blob[:-72])
        digest = hashlib.sha512(blob).hexdigest()
        record = dict(id=19, game="test-game", sha512=digest, title="Example", description="", compatibility=facts)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "builds" / "test-game" / (digest + ".arc")
            path.parent.mkdir(parents=True)
            path.write_bytes(blob)

            def sign(body, _key):
                self.assertEqual(body.read_bytes(), frozen_body)
                return b"ARSG" + b"S" * 68
            with patch.object(reviewed, "sign_file", sign):
                (folder, signed), _ = reviewed.materialize(record, root, root, None, None)
            self.assertEqual(json.loads((folder / "game.json").read_text())["min_system"], "0.2.1")
            self.assertEqual(reviewed.checked_body(signed.read_bytes(), "test-game")[3], facts)
            game = {"min_system": "0.2.1"}
            reviewed.annotate_catalog_game(game, record)
            self.assertEqual(game["build_sha512"], digest)
            with self.assertRaisesRegex(ValueError, "catalog minimum OS differs"):
                reviewed.annotate_catalog_game({"min_system": "0.0.0"}, record)
            with self.assertRaisesRegex(ValueError, "does not match the reviewed package"):
                reviewed.materialize(dict(record, compatibility=dict(facts, min_system="0.2.9")),
                                     root, root, None, None)
            path.write_bytes(blob[:-1])
            with self.assertRaisesRegex(ValueError, "build hash mismatch"):
                reviewed.materialize(record, root, root, None, None)

    def test_admits_both_sdk_pins(self):
        for sdk in [(0, 2, 0), (0, 2, 1)]:
            with self.subTest(sdk=sdk):
                facts = reviewed.checked_body(package(sdk=sdk), "test-game")[3]
                self.assertEqual(facts["sdk_version"], ".".join(map(str, sdk)))

    def test_unknown_required_interface_is_not_bypassed(self):
        with self.assertRaisesRegex(ValueError, "unsupported required Arclet interface"):
            reviewed.checked_body(package(interfaces=((17, True),)), "test-game")

    def test_permissions_in_bit_order(self):
        facts = reviewed.checked_body(package(permissions=7), "test-game")[3]
        self.assertEqual(facts["permissions"], ["net", "cloud-database", "cloud-files"])

    def test_refused_packages(self):
        for changes, error in [
            (dict(fmt=0), "not an ABI 1.0 package"),
            (dict(abi=(0, 3)), "is not 1.0"),
            (dict(sdk=(0, 1, 12)), "require game SDK 0.2.0"),
            (dict(floor=(0, 1, 54)), "floor"),
            (dict(min_os=(0, 2, 0), floor=(0, 2, 1)), "floor"),
            (dict(game="other-game"), "reviewed Game ID"),
        ]:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, error):
                    reviewed.checked_body(package(**changes), "test-game")

    def test_sessions_need_the_online_interface(self):
        blob = package(sessions=True)
        body, _, _, facts = reviewed.checked_body(blob, "test-game")
        self.assertEqual(len(body), len(blob) - 72)
        broken = bytearray(blob)
        broken[28 + 43] -= 1  # drop the online interface from the list
        with self.assertRaisesRegex(ValueError, "sessions policy"):
            reviewed.checked_body(bytes(broken), "test-game")

    def test_tamper(self):
        blob = package()
        for bad in (blob[:-72], blob[:400], blob + b"extra"):
            with self.subTest(size=len(bad)):
                with self.assertRaises(ValueError):
                    reviewed.checked_body(bad, "test-game")


if __name__ == "__main__":
    unittest.main()
