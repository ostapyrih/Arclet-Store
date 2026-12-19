"""Exercise Store signing from an immutable, reviewed package, without credentials."""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest

import reviewed


def fixture(sdk_patch=6, abi_minor=1, floor_patch=36, cloud=False, required=False, files=False, sessions=False, r3d=False):
    body = bytearray(320)
    reviewed.HEADER.pack_into(body, 0, b"ACL0", 0, 28, 28, 256, 284, 1, 0x53010403 if sessions else 0)
    struct.pack_into("<4sHHIBBBBIIII", body, 28, b"ARCM", 0, 256, 0x010000, 1, 3, 2, 4,
                     16, 48, 1, 3)
    features = (512 if cloud else 0) | (1024 if files else 0) | (256 if sessions else 0) | (2048 if r3d else 0)
    if features:
        struct.pack_into("<II", body, 52, 1 | (features if required else 0), 3 | features)
    body[76:85] = b"test-game"
    reviewed.SEGMENT.pack_into(body, 284, 2, 0, abi_minor, 316, 4, 0, 0, 0, 0)
    body += struct.pack("<4sHH10H", b"ACMP", 1, 60, 0, 1, sdk_patch, 0, 1, max(37, floor_patch), 0, 1, floor_patch, int(floor_patch < 37))
    body += hashlib.sha256(body).digest()
    return bytes(body) + b"ARSG" + bytes(68)


expected = dict(
    sdk_version="0.1.6", min_system="0.1.37", min_system_floor="0.1.36", display=["mono", "color"],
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

    def test_package_sdk_registry(self):
        actual = reviewed.checked_body(fixture(), "test-game")[3]
        self.assertEqual(actual, expected)
        runtime = reviewed.checked_body(fixture(sdk_patch=8, floor_patch=50), "test-game")[3]
        self.assertEqual(runtime["sdk_version"], "0.1.8")
        self.assertEqual(runtime["min_system_floor"], "0.1.50")
        with self.assertRaisesRegex(ValueError, "require Arclet SDK 0.1.6"):
            reviewed.checked_body(fixture(sdk_patch=2), "test-game")
        for changes, error in [
            (dict(sdk_patch=6, abi_minor=2), "ABI does not match"),
            (dict(sdk_patch=6, floor_patch=35), "floor is too low"),
            (dict(sdk_patch=3), "require Arclet SDK 0.1.6"),
            (dict(sdk_patch=5), "require Arclet SDK 0.1.6"),
        ]:
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, error):
                    reviewed.checked_body(fixture(**changes), "test-game")

    def test_cloud_database_floor(self):
        for required in (True, False):
            with self.subTest(required=required):
                with self.assertRaisesRegex(ValueError, "Cloud Data Database requires Arclet OS 0.1.43"):
                    reviewed.checked_body(fixture(cloud=True, required=required, floor_patch=42), "test-game")
                facts = reviewed.checked_body(
                    fixture(cloud=True, required=required, floor_patch=43), "test-game")[3]
                self.assertEqual(facts["min_system_floor"], "0.1.43")
                self.assertIn("cloud-database", facts["requires" if required else "uses"]["features"])

    def test_sdk_019_keeps_the_abi_and_cloud_floors(self):
        for floor, cloud, files, feature in (
            (36, False, False, None),
            (43, True, False, "cloud-database"),
            (48, False, True, "cloud-files"),
            (50, True, True, "cloud-files"),
        ):
            with self.subTest(floor=floor):
                game = fixture(sdk_patch=9, floor_patch=floor, cloud=cloud, files=files, required=True)
                facts = reviewed.checked_body(game, "test-game")[3]
                self.assertEqual(facts["sdk_version"], "0.1.9")
                self.assertEqual(facts["min_system_floor"], f"0.1.{floor}")
                if feature:
                    self.assertIn(feature, facts["requires"]["features"])

        for change, err in (
            (dict(floor_patch=35), "floor is too low"),
            (dict(abi_minor=2), "ABI does not match"),
            (dict(cloud=True, floor_patch=42), "Cloud Data Database requires"),
            (dict(files=True, floor_patch=47), "Cloud Data Files requires"),
        ):
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, err):
                    reviewed.checked_body(fixture(sdk_patch=9, **change), "test-game")

    def test_sdk_0110_needs_abi_02_and_os_0152(self):
        facts = reviewed.checked_body(fixture(sdk_patch=10, abi_minor=2, floor_patch=52), "test-game")[3]
        self.assertEqual((facts["sdk_version"], facts["min_system_floor"]), ("0.1.10", "0.1.52"))
        for change, err in (
            (dict(abi_minor=2, floor_patch=51), "floor is too low"),
            (dict(abi_minor=1, floor_patch=52), "ABI does not match"),
        ):
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, err):
                    reviewed.checked_body(fixture(sdk_patch=10, **change), "test-game")

    def test_sdk_0111_needs_abi_03_and_os_0154(self):
        facts = reviewed.checked_body(fixture(sdk_patch=11, abi_minor=3, floor_patch=54, r3d=True, required=True),
                                      "test-game")[3]
        self.assertEqual((facts["sdk_version"], facts["min_system_floor"]), ("0.1.11", "0.1.54"))
        self.assertIn("3d", facts["requires"]["features"])
        for patch, change, err in (
            (11, dict(abi_minor=3, floor_patch=53), "floor is too low"),
            (11, dict(abi_minor=2, floor_patch=54), "ABI does not match"),
            (10, dict(abi_minor=2, floor_patch=52, r3d=True), "3D requires"),
        ):
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, err):
                    reviewed.checked_body(fixture(sdk_patch=patch, **change), "test-game")

    def test_sdk_0112_packs_3d_games(self):
        facts = reviewed.checked_body(fixture(sdk_patch=12, abi_minor=3, floor_patch=54, r3d=True, required=True),
                                      "test-game")[3]
        self.assertEqual((facts["sdk_version"], facts["min_system_floor"]), ("0.1.12", "0.1.54"))
        self.assertIn("3d", facts["requires"]["features"])
        with self.assertRaisesRegex(ValueError, "ABI does not match"):
            reviewed.checked_body(fixture(sdk_patch=12, abi_minor=2, floor_patch=54), "test-game")

    def test_reviewed_sessions_metadata_omits_retired_key(self):
        blob = fixture(sdk_patch=9, required=True, sessions=True)
        digest = hashlib.sha512(blob).hexdigest()
        body, _, _, facts = reviewed.checked_body(blob, "test-game")
        record = dict(id=19, game="test-game", sha512=digest, title="Example", description="", compatibility=facts)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "builds" / "test-game" / (digest + ".arc")
            path.parent.mkdir(parents=True)
            path.write_bytes(blob)
            def sign(candidate, _key):
                self.assertEqual(candidate, body)
                return b"ARSG" + b"S" * 68
            (folder, package), _ = reviewed.materialize(record, root, root, None, None, sign)
            metadata = json.loads((folder / "game.json").read_text())
            self.assertEqual(metadata["sessions"], dict(max_players=4, player_create=True, relay=True, wasm=False))
            self.assertEqual(package.read_bytes()[:-72], body)

    def test_exact_native_fixture(self):
        file = os.environ.get("ARCLET_STORE_SDK016_FIXTURE")
        if not file:
            self.skipTest("requires isolated CLI-built SDK 0.1.6 database-demo.arc")
        blob = Path(file).read_bytes()
        digest = hashlib.sha512(blob).hexdigest()
        self.assertEqual(digest, os.environ["ARCLET_STORE_SDK016_FIXTURE_SHA512"])
        body, version, _, facts = reviewed.checked_body(blob, "database-demo")
        self.assertEqual(version, (0, 1, 0))
        self.assertEqual(facts["sdk_version"], "0.1.6")
        self.assertEqual(facts["min_system_floor"], "0.1.43")
        self.assertIn("cloud-database", facts["requires"]["features"])
        record = dict(id=19, game="database-demo", sha512=digest, title="Example", description="", compatibility=facts)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "builds" / "database-demo" / (digest + ".arc")
            path.parent.mkdir(parents=True)
            path.write_bytes(blob)
            def sign(candidate, _key):
                self.assertEqual(candidate, body)
                # Synthetic envelope only: no Store signing key in this test.
                return b"ARSG" + b"S" * 68
            (folder, package), _ = reviewed.materialize(record, root, root, None, None, sign)
            self.assertEqual(json.loads((folder / "game.json").read_text())["min_system"], "0.1.43")
            self.assertEqual(reviewed.checked_body(package.read_bytes(), "database-demo")[3], facts)

    def test_legacy_and_tamper(self):
        blob = fixture()
        legacy = blob[:320] + blob[-72:]
        with self.assertRaisesRegex(ValueError, "compatibility metadata"):
            reviewed.checked_body(legacy, "test-game")
        for bad in (blob[:-72], blob[:324], blob + b"extra", blob[:316] + b"X" + blob[317:]):
            with self.assertRaises(ValueError):
                reviewed.checked_body(bad, "test-game")


if __name__ == "__main__":
    unittest.main()
