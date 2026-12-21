"""Contract tests for the paginated, signed Store publisher."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import catalog_v1 as v1

ROOT = bytes(range(32))


def sign(data, _key):
    return b"ARSG" + ROOT[:4] + hashlib.sha512(ROOT + data).digest()


def verify(key, data, signature):
    return key == ROOT and signature == sign(data, None)[8:]


def game(n, **kwargs):
    row = dict(id=f"game-{n}", url=f"games/game-{n}.arc", version="1.0.0",
               name={"en": f"Game {n}", "uk": f"Гра {n}"}, description={"en": "Дім 🏠 " * 120},
               genre="arcade", size=63, sha512="a" * 128, arch=["esp32", "esp32s3"],
               server=1, sessions={"seats": 4}, build_sha512="c" * 128, publisher="Studio", author="Author",
               downloads={"esp32s3": {"url": f"games/game-{n}-s3.arc", "size": 63, "sha512": "b" * 128}},
               cover=f"games/game-{n}/cover.png", screenshots=[f"games/game-{n}/screen.jpg"])
    row.update(kwargs)
    return row


DRIVER = {"provides": "render3d", "version": 1, "priority": 0, "hardware": ["color-display"]}


class PagedCatalog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.site = Path(temp.name)
        self.catalog = dict(format=0, date="2026-12-15",
                            games=[game(2), game(1, kind="system"), game(3)])

    def test_contract_retains_public_order_and_asset_paths(self):
        result = v1.documents(self.catalog)
        index = json.loads(result["index.json"])
        prefix = index["revision"] + "/"
        self.assertRegex(index["revision"], r"^[0-9a-f]{64}$")
        self.assertEqual((index["format"], index["pages"], index["total"]), (1, 1, 2))
        page = json.loads(result[prefix + "pages/1.json"])
        self.assertEqual([x["id"] for x in page["games"]], ["game-2", "game-3"])
        row = page["games"][0]
        self.assertLessEqual(len(row["description"]["en"].encode()), 128)
        self.assertNotIn("downloads", row)
        self.assertNotIn("url", row)
        self.assertEqual(row["cover"], v1.PUBLIC_BASE + "games/game-2/cover.png")
        self.assertEqual((row["server"], row["sessions"], row["author"], row["publisher"]),
                         (1, True, "Author", "Studio"))
        state = json.loads(result[prefix + "system.json"])
        self.assertEqual([x["id"] for x in state["games"]], ["game-1"])
        detail = json.loads(result[prefix + "games/game-2.json"])["game"]
        self.assertEqual(detail["url"], v1.PUBLIC_BASE + "games/game-2.arc")
        self.assertEqual(detail["downloads"]["esp32s3"]["url"], v1.PUBLIC_BASE + "games/game-2-s3.arc")
        self.assertEqual(detail["screenshots"], [v1.PUBLIC_BASE + "games/game-2/screen.jpg"])
        self.assertTrue(detail["description"]["en"].endswith(" 🏠 "))

    def test_byte_bounded_pages_split_even_before_eighth_record(self):
        self.catalog["games"] = [game(i, requires={"flags": "𐍈" * 750}) for i in range(13)]
        files = v1.documents(self.catalog)
        index = json.loads(files["index.json"])
        self.assertEqual(index["total"], 13)
        self.assertGreater(index["pages"], 2)
        for name, body in files.items():
            if "/pages/" in name:
                self.assertLessEqual(len(body), 8192)
                self.assertLessEqual(len(json.loads(body)["games"]), 8)
        # With metadata trimmed to normal proportions, the count cap still applies.
        self.catalog["games"] = [game(i) for i in range(30)]
        files = v1.documents(self.catalog)
        self.assertEqual(json.loads(files["index.json"])["pages"], 4)

    def test_signed_roundtrip_deterministic_and_changed_revision(self):
        v1.write(self.site, self.catalog, None, b"", sign)
        stable = v1.read(self.site, ROOT, verify)
        self.assertEqual(v1.documents(self.catalog), v1.documents(stable))
        before = json.loads((self.site / "v1/index.json").read_bytes())["revision"]
        self.catalog["games"][0]["description"]["en"] = "new metadata"
        v1.write(self.site, self.catalog, None, b"", sign)
        after = json.loads((self.site / "v1/index.json").read_bytes())["revision"]
        self.assertNotEqual(before, after)
        self.assertFalse((self.site / "v1" / before).exists())
        self.assertEqual(v1.documents(self.catalog), v1.documents(v1.read(self.site, ROOT, verify)))

    def test_tampering_and_signed_summary_mismatch_fail_without_legacy_fallback(self):
        v1.write(self.site, self.catalog, None, b"", sign)
        legacy = v1.wire(self.catalog)
        (self.site / "catalog.json").write_bytes(legacy)
        (self.site / "catalog.json.sig").write_bytes(sign(legacy, None))
        rev = json.loads((self.site / "v1/index.json").read_bytes())["revision"]
        page = self.site / "v1" / rev / "pages/1.json"
        row = json.loads(page.read_bytes())
        row["games"][0]["genre"] = "racing"
        forged = v1.wire(row)
        page.write_bytes(forged)
        with self.assertRaisesRegex(ValueError, "signature"):
            v1.read(self.site, ROOT, verify)
        page.with_suffix(".json.sig").write_bytes(sign(forged, None))
        with self.assertRaisesRegex(ValueError, "summary"):
            v1.read(self.site, ROOT, verify)
        (self.site / "v1/index.json").unlink()
        with self.assertRaises(FileNotFoundError):
            v1.read(self.site, ROOT, verify)

    def test_signed_obsolete_v1_and_flat_catalog_cannot_be_read(self):
        v1.write(self.site, self.catalog, None, b"", sign)
        index = self.site / "v1/index.json"
        old = json.loads(index.read_bytes())
        del old["schema"]
        old["max_game_package_bytes"] = 134217728
        obsolete = v1.wire(old)
        index.write_bytes(obsolete)
        index.with_suffix(".json.sig").write_bytes(sign(obsolete, None))
        with self.assertRaisesRegex(ValueError, "schema"):
            v1.read(self.site, ROOT, verify)
        index.unlink()
        (self.site / "catalog.json").write_bytes(v1.wire(self.catalog))
        with self.assertRaises(FileNotFoundError):
            v1.read(self.site, ROOT, verify)

    def test_rejects_duplicate_ids_cross_origin_and_overflow(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            v1.documents(dict(self.catalog, games=[game(1), game(1, kind="system")]))
        with self.assertRaisesRegex(ValueError, "Store root"):
            v1.documents(dict(self.catalog, games=[game(1, url="https://example.net/game.arc")]))
        with self.assertRaisesRegex(ValueError, "Store root"):
            v1.documents(dict(self.catalog, games=[game(1, cover="games/%2e%2e/%2e%2e/private.png")]))
        with self.assertRaisesRegex(ValueError, "game detail"):
            v1.documents(dict(self.catalog, games=[game(1, other_field="x" * 17000)]))
        with self.assertRaisesRegex(ValueError, "system catalog"):
            v1.documents(dict(self.catalog, games=[game(1, kind="system", other_field="x" * 17000)]))

    def test_sessions_require_original_not_served_build_digest(self):
        row = game(1)
        del row["build_sha512"]
        with self.assertRaisesRegex(ValueError, "approved source build digest"):
            v1.documents(dict(self.catalog, games=[row]))

    def test_a_driver_says_what_it_provides_and_needs(self):
        for bad in (None, dict(DRIVER, provides="gpu"), dict(DRIVER, version=0), dict(DRIVER, priority=-1),
                    dict(DRIVER, hardware=["laser"]), {k: v for k, v in DRIVER.items() if k != "hardware"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                v1.documents(dict(self.catalog, games=[game(1), game(2, kind="driver", driver=bad)]))

    def test_drivers_travel_with_the_system_list(self):
        result = v1.documents(dict(self.catalog, games=[game(1), game(2, kind="driver", driver=DRIVER), game(3, kind="system")]))
        prefix = next(k for k in result if k.endswith("system.json"))[:-len("system.json")]
        system = json.loads(result[prefix + "system.json"])
        self.assertEqual({g["kind"] for g in system["games"]}, {"driver", "system"})
        self.assertNotIn(b'"driver"', b"".join(v for k, v in result.items() if "page" in k))

    def test_empty_game_index_and_system_bundle(self):
        self.catalog["games"] = [game(1, kind="system")]
        v1.write(self.site, self.catalog, None, b"", sign)
        index = json.loads((self.site / "v1/index.json").read_bytes())
        self.assertEqual((index["pages"], index["total"]), (0, 0))
        self.assertEqual(v1.read(self.site, ROOT, verify)["games"][0]["id"], "game-1")
