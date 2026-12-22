"""The whole publisher on synthetic packages: approvals in, a site the console's own code accepts out.

  ARCLET=../Arclet python3 -m unittest discover -s tools     (after ./arclet bootstrap-toolchain there)
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ARCLET = Path(os.environ.get("ARCLET", Path(__file__).resolve().parents[2] / "Arclet")).resolve()
sys.path.insert(0, str(ARCLET / "os/tools"))
import arccatalog  # noqa: E402
import arckeys  # noqa: E402
import catalog_v1  # noqa: E402
import ed25519  # noqa: E402
import previous  # noqa: E402
import publish  # noqa: E402
import reviewed  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mP4z8AAAAMBAQD3A0FDAAAAAElFTkSuQmCC")
BASE = catalog_v1.PUBLIC_BASE


def package(gid, target, version=(1, 0, 0), kind="game", code=b"\0\0\0\0", min_os=(0, 2, 0)):
    core = {"core": ((1, 0), True), "gfx": ((1, 0), True)}
    if kind == "system":
        core["system"] = ((1, 0), True)
    manifest = arccatalog.arclet_compat.pack_manifest({
        "kind": kind, "version": version, "sdk": (0, 2, 1), "min_os": min_os, "os_floor": (0, 2, 0),
        "panels": ["mono", "color"], "canvas": {"min": (128, 64), "formats": ["index4"]},
        "requires": {"actions": [], "buttons": ["up"], "axes": 0, "hardware": []},
        "uses": {"actions": [], "buttons": ["up", "a"], "axes": 0, "hardware": []},
        "pointer": "none", "interfaces": core, "permissions": [], "ram": 9000, "ram_wanted": 9000, "preview": (0, 0, 0),
        "id": gid, "title_en": gid, "title_uk": gid, "author": "Tester", "net_hosts": []})
    head = reviewed.HEADER.size
    table = head + len(manifest)
    start = table + reviewed.SEGMENT.size
    return (reviewed.HEADER.pack(b"ACL0", 1, head, head, len(manifest), table, 1, 0) + manifest
            + reviewed.SEGMENT.pack(reviewed.TARGETS[target], 1, 0, start, len(code), 0, 0, 0, 0) + code
            + b"ARSG" + bytes(68))


class Publish(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.builds = self.root / "builds-repo"
        for name in ("root", "store"):
            seed = bytes([len(name)] * 32)
            (self.root / f"{name}.key").write_text(seed.hex())
            (self.root / f"{name}.pub").write_text(ed25519.public_key(seed).hex())
        arckeys.cert(str(self.root / "root.key"), str(self.root / "store.pub"), "store", str(self.root / "store.cert"))
        folder = self.root / "store-app"
        folder.mkdir()
        (folder / "game.json").write_text(json.dumps({"id": "store", "kind": "system", "name": {"en": "Store"}}))
        self.modules = []
        packages = {}
        for target in reviewed.TARGETS:
            packages[target] = folder / f"{target}.arc"
            packages[target].write_bytes(package("store", target, kind="system"))
        self.modules.append((folder, packages))
        self.sites = 0

    def asset(self, game, extra=b""):
        data = PNG + extra
        name = hashlib.sha512(data).hexdigest() + ".png"
        path = self.builds / "assets" / game / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return name

    def release(self, game="demo", review=1, version=(1, 0, 0), targets=("esp32", "esp32s3"), **fields):
        builds = {}
        for target in targets:
            blob = package(game, target, version)
            digest = hashlib.sha512(blob).hexdigest()
            path = self.builds / "builds" / game / (digest + ".arc")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
            builds[target] = {"sha512": digest, "bytes": len(blob), "compatibility": {
                "min_system": "0.2.0", "manifest": blob[28:28 + reviewed.MANIFEST_BYTES].hex()}}
        screens = {f"screen{i}": self.asset(game, bytes([i])) for i in (1, 2)}
        return dict({"id": review, "game": game, "title": "Демо", "title_en": "Demo", "description": "", "genre": "arcade",
                     "description_en": "A demo", "publisher": "Author", "assets": dict(screens, icon=self.asset(game)),
                     "source_digest": hashlib.sha512(f"{game}{version}".encode()).hexdigest(),
                     "version": version[0] << 16 | version[1] << 8 | version[2], "builds": builds}, **fields)

    def listing(self, game="demo", review=2, **fields):
        return dict({"kind": "listing", "id": review, "game": game, "title": "", "title_en": "Renamed", "description": "",
                     "description_en": "New text", "genre": "puzzle", "assets": {}, "removed_assets": []}, **fields)

    def site(self, releases, listings=None, unlisted=(), archive=None):
        self.sites += 1
        out = self.root / f"site{self.sites}"
        out.mkdir()
        publish.publish(out, releases, listings or {}, self.modules, self.builds, self.root / "store.key",
                        self.root / "store.cert", set(unlisted), BASE, archive)
        return out

    def game(self, site, game="demo"):
        revision = json.loads((site / "v1/index.json").read_text())["revision"]
        return json.loads((site / f"v1/{revision}/games/{game}.json").read_text())["game"]

    def test_console_and_catalog(self):
        demo, one = self.release(), self.release("only-s3", review=5, targets=("esp32s3",))
        site = self.site({"demo": demo, "only-s3": one})
        row = self.game(site)
        self.assertEqual(row["source_digest"], demo["source_digest"])
        self.assertEqual(set(row["targets"]), {"esp32", "esp32s3"})
        for target, entry in row["targets"].items():
            data = (site / entry["url"].removeprefix(BASE)).read_bytes()
            self.assertEqual((len(data), hashlib.sha512(data).hexdigest()), (entry["size"], entry["sha512"]))
            self.assertEqual(entry["build_sha512"], demo["builds"][target]["sha512"])
            cert, signature = data[-200:-72], data[-72:]
            self.assertEqual(cert, (self.root / "store.cert").read_bytes())
            self.assertTrue(ed25519.verify(cert[8:40], data[:-72], signature[8:]))
        self.assertFalse({"url", "size", "sha512", "arch", "downloads"} & set(row))
        self.assertEqual(len(row["screenshots"]), 2)
        for path in row["screenshots"]:
            self.assertTrue((site / path.removeprefix(BASE)).is_file())
        self.assertEqual(base64.b64decode(row["icon_base64"]), bytes([0xE0]) * 256)
        self.assertEqual((self.site({"demo": demo, "only-s3": one}) / "v1/index.json").read_bytes(),
                         (site / "v1/index.json").read_bytes())  # the same approvals give the same revision
        subprocess.run([sys.executable, ARCLET / "os/tests/run_store_site.py", site / "v1", self.root / "root.pub"], check=True)

    def test_listing(self):
        releases = {"demo": self.release()}
        first = self.listing(review=2, assets={"cover": self.asset("demo", b"cover")})
        listings = reviewed.accept_listing({}, releases, first)
        self.assertEqual(reviewed.accept_listing(listings, releases, first), listings)
        with self.assertRaises(ValueError):
            reviewed.accept_listing(listings, releases, dict(first, title_en="Other"))
        listings = reviewed.accept_listing(listings, releases, self.listing(review=3, removed_assets=["icon"]))
        before, after = self.game(self.site(releases)), self.game(self.site(releases, listings))
        self.assertEqual(before["targets"], after["targets"])
        self.assertEqual((after["name"]["uk"], after["genre"], after["listing_review_id"]), ("Renamed", "puzzle", 3))
        self.assertIn("listing-3/cover.png", after["cover"])  # inherited from the listing before
        self.assertNotIn("icon_base64", after)
        self.assertEqual(before["screenshots"], after["screenshots"])
        for stale in (self.listing(review=1), self.listing("absent", review=9)):
            with self.assertRaises(ValueError):
                reviewed.accept_listing({}, releases, stale)

    def test_approvals(self):
        first = self.release()
        records = reviewed.accept_release({}, first)
        self.assertEqual(reviewed.accept_release(records, first), records)
        newer = self.release(review=4, version=(1, 1, 0))
        self.assertEqual(reviewed.accept_release(records, newer)["demo"], newer)
        for wrong in (dict(first, title="Changed"), self.release(review=3), dict(newer, id=0), dict(newer, builds={}),
                      dict(newer, builds={"linux": newer["builds"]["esp32"]}), dict(newer, genre="unknown"),
                      dict(newer, sha512="a" * 128, source_digest=None), dict(newer, assets={"screen1": newer["assets"]["screen1"]})):
            with self.assertRaises(ValueError):
                reviewed.accept_release(records, wrong)
        with patch.object(publish, "HERE", self.root):
            reviewed.save(self.root / "reviewed-releases.json", records)
            reviewed.save(self.root / "reviewed-listings.json", reviewed.accept_listing({}, records, self.listing()))
            self.assertEqual(set(publish.approvals(None)[1]), {"demo"})
            self.assertEqual(publish.approvals(newer), ({"demo": newer}, {}))  # a release replaces an older listing

    def test_only_the_reviewed_bytes(self):
        demo = self.release()
        path = self.builds / "builds/demo" / (demo["builds"]["esp32"]["sha512"] + ".arc")
        original = path.read_bytes()
        path.write_bytes(original[:-1] + b"x")
        with self.assertRaisesRegex(ValueError, "damaged"):
            self.site({"demo": demo})
        path.write_bytes(original)
        swapped = dict(demo, builds=dict(demo["builds"], esp32=demo["builds"]["esp32s3"]))
        manifest = dict(demo, builds=dict(demo["builds"], esp32=dict(demo["builds"]["esp32"], compatibility={"manifest": "00"})))
        for wrong in (swapped, manifest, dict(demo, version=1)):
            with self.assertRaises(ValueError):
                self.site({"demo": wrong})

    def test_unlisted_and_store_art(self):
        records = {"microcity": self.release("microcity", assets={}), "demo": self.release(review=2)}
        site = self.site(records, unlisted=["demo"])
        row = self.game(site, "microcity")
        self.assertTrue((site / row["cover"].removeprefix(BASE)).is_file())
        self.assertIn("icon_base64", row)
        self.assertFalse((site / "games/demo-1.0.0.esp32.arc").exists())

    def test_pages(self):
        records = {f"game-{i}": self.release(f"game-{i}", review=i + 1) for i in range(20)}
        site = self.site(records)
        index = json.loads((site / "v1/index.json").read_text())
        rows = []
        for page in range(1, index["pages"] + 1):
            data = (site / f"v1/{index['revision']}/pages/{page}.json").read_bytes()
            self.assertLessEqual(len(data), catalog_v1.PAGE_BYTES)
            rows += json.loads(data)["games"]
        self.assertEqual([r["id"] for r in rows], [f"game-{i}" for i in reversed(range(20))])
        self.assertEqual(rows[0]["targets"], {t: {"size": e["size"]} for t, e in self.game(site, "game-19")["targets"].items()})

    def test_a_cached_index_still_works(self):
        sites, archive = [], None
        for i in range(previous.KEEP + 2):
            sites.append(self.site({"demo": self.release(review=i + 1, version=(1, i, 0))}, archive=archive))
            archive = self.root / f"pages{i}.tar"
            with tarfile.open(archive, "w") as tar:
                tar.add(sites[-1], arcname=".")
        def documents(site):
            revision = json.loads((site / "v1/index.json").read_text())["revision"]
            return {p.relative_to(site): p.read_bytes() for p in (site / "v1" / revision).rglob("*") if p.is_file()}
        last = sites[-1]
        for old in sites[1:]:
            for name, data in documents(old).items():
                self.assertEqual((last / name).read_bytes(), data)
            for entry in self.game(old)["targets"].values():
                data = (last / entry["url"].removeprefix(BASE)).read_bytes()
                self.assertEqual(hashlib.sha512(data).hexdigest(), entry["sha512"])
        self.assertFalse(any((last / name).exists() for name in documents(sites[0])))
        self.assertFalse((last / "games/demo-1.0.0.esp32.arc").exists())
        again = self.site({"demo": self.release(review=previous.KEEP + 2, version=(1, previous.KEEP + 1, 0))}, archive=archive)
        self.assertEqual(json.loads((again / previous.KEPT).read_text()), json.loads((last / previous.KEPT).read_text()))
        subprocess.run([sys.executable, ARCLET / "os/tests/run_store_site.py", last / "v1", self.root / "root.pub"], check=True)


if __name__ == "__main__":
    unittest.main()
