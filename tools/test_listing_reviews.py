"""Run without network: ARCLET_SDK=../Arclet python3 -m unittest discover -s tools -p test_listing_reviews.py."""
import base64
import hashlib
import json
import os
import shutil
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import catalog_v1
import listing_reviews
import publish

SDK = Path(os.environ.get("ARCLET_SDK", "../Arclet")).resolve()


TOOLS = "os/tools" if (SDK / "os/tools/arccatalog.py").is_file() else "sdk/tools"


@unittest.skipUnless((SDK / TOOLS / "ed25519.py").is_file(), "set ARCLET_SDK to an Arclet checkout")
class ListingPublish(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / "deployed"
        (self.base / "games").mkdir(parents=True)
        self.used = {"games/tiny-1.0.0.arc": b"signed original", "games/tiny-1.0.0-s3.arc": b"signed s3"}
        for path, data in self.used.items():
            (self.base / path).write_bytes(data)
        def entry(path):
            return dict(url=path, size=len(self.used[path]), sha512=hashlib.sha512(self.used[path]).hexdigest())
        self.catalog = dict(date="2026-01-01", games=[dict(
            id="tiny", name={"en":"Original"}, description={"en":"Old copy"}, version="1.0.0", genre="rpg",
            review_id=7, build_sha512="a"*128, cover="games/tiny/cover.svg",
            icon_base64=base64.b64encode(bytes(256)).decode(), downloads={"esp32s3":entry("games/tiny-1.0.0-s3.arc")},
            **entry("games/tiny-1.0.0.arc"))])
        self.sdk = self.root / "sdk"
        (self.sdk / TOOLS).parent.mkdir(parents=True)
        (self.sdk / TOOLS).symlink_to(SDK / TOOLS, target_is_directory=True)
        (self.sdk / "keys").mkdir()
        sys.path.insert(0, str(SDK / TOOLS))
        self.addCleanup(sys.path.remove, str(SDK / TOOLS))
        import arckeys
        import arcrelease
        import ed25519
        self.sign, self.verify = arcrelease.sign, ed25519.verify
        seed = bytes(range(32))
        self.pub = ed25519.public_key(seed)
        (self.sdk / "keys/project.pub").write_text(self.pub.hex())
        root_key = self.root / "root-test.key"
        root_key.write_text(seed.hex())
        publisher = bytes(reversed(seed))
        self.key = self.root / "store-test.key"
        self.key.write_text(publisher.hex())
        store_pub = self.root / "store-test.pub"
        store_pub.write_text(ed25519.public_key(publisher).hex())
        self.cert = self.root / "store-test.cert"
        arckeys.cert(root_key, store_pub, "store", self.cert)
        self.private = self.root / "private"
        (self.private / "assets/tiny").mkdir(parents=True)
        image = self.root / "icon.png"
        Image.new("RGB", (16,16), (224,96,0)).save(image)
        data = image.read_bytes()
        self.media = self.private / "assets/tiny" / (hashlib.sha512(data).hexdigest()+".png")
        self.media.write_bytes(data)
        self.record = dict(kind="listing", id=11, game="tiny", title="Нова назва", title_en="New title",
                           description="Новий опис", description_en="New copy", assets={"icon":self.media.name},
                           removed_assets=[])
        self.registry = self.root / "reviewed-listings.json"
        (self.root / "store.json").write_text('{"catalog_mode": "dual"}')
        shutil.copyfile(Path(publish.HERE, "favicon.svg"), self.root / "favicon.svg")
        self.archive = self.root / "artifact.tar"
        self.make_artifact()

    def make_artifact(self, corrupt=False):
        data = json.dumps(self.catalog).encode()
        (self.base / "catalog.json").write_bytes(data)
        (self.base / "catalog.json.sig").write_bytes(b"bad" if corrupt else self.cert.read_bytes()+self.sign(data,self.key))
        with tarfile.open(self.archive, "w") as archive:
            for child in self.base.iterdir():
                archive.add(child,arcname=child.name)

    def publish(self, target="site"):
        out = self.root / target
        argv = ["publish.py", "--arclet", str(self.sdk), "--out", str(out), "--key", str(self.key),
                "--builds", str(self.private), "--listing-base", str(self.archive), "--cert", str(self.cert)]
        with patch.object(publish, "HERE", str(self.root)), patch.object(sys, "argv", argv), \
                patch.dict(os.environ, {"REVIEWED_RELEASE":json.dumps(self.record)}):
            publish.main()
        return out

    def test_listing_changes_only_metadata_and_retries(self):
        self.record["genre"] = "adventure"
        site = self.publish()
        data = (site/"catalog.json").read_bytes()
        listing_reviews.verify_catalog(data,(site/"catalog.json.sig").read_bytes(),self.pub,self.verify)
        result = json.loads(data)
        self.assertEqual(listing_reviews.build_fields(result),listing_reviews.build_fields(self.catalog))
        row = result["games"][0]
        self.assertEqual(row["listing_review_id"],11)
        self.assertEqual(row["name"]["en"],"New title")
        self.assertEqual(row["genre"], "adventure")
        self.assertEqual(row["description"]["en"],"New copy")
        self.assertEqual(row["cover"],"games/tiny/cover.svg")
        self.assertNotEqual(row["icon_base64"],self.catalog["games"][0]["icon_base64"])
        for path, contents in self.used.items():
            self.assertEqual((site/path).read_bytes(),contents)
        self.assertIn("New title",(site/"index.html").read_text())
        self.assertEqual((self.publish("retry")/"catalog.json").read_bytes(),data)
        self.record["title_en"] = "Unreviewed retry"
        with self.assertRaisesRegex(ValueError,"changed during retry"):
            self.publish("bad-retry")

    def test_corrupt_inputs_do_not_record_publication(self):
        raw = self.media.read_bytes()
        self.media.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError,"image hash"):
            self.publish()
        self.assertFalse(self.registry.exists())
        self.media.write_bytes(raw)
        (self.base / "games/tiny-1.0.0.arc").write_bytes(b"other")
        self.make_artifact()
        with self.assertRaisesRegex(ValueError,"build hash"):
            self.publish("bad-build")
        self.assertFalse(self.registry.exists())
        self.make_artifact(corrupt=True)
        with self.assertRaisesRegex(ValueError,"signature"):
            self.publish("bad-signature")

    def test_historic_listing_retry_without_category_keeps_prior_choice(self):
        self.record["genre"] = "simulation"
        first = self.publish()
        self.catalog = json.loads((first / "catalog.json").read_bytes())
        self.make_artifact()
        self.record["id"] += 1
        self.record.pop("genre")
        site = self.publish("second")
        self.assertEqual(json.loads((site / "catalog.json").read_bytes())["games"][0]["genre"], "simulation")
        saved = listing_reviews.registry_with(self.registry)["tiny"]
        self.assertNotIn("genre", saved["review"])
        self.assertEqual(saved["effective"]["genre"], "simulation")
        self.assertEqual((self.publish("repeat") / "catalog.json").read_bytes(), (site / "catalog.json").read_bytes())

    def test_publish_v1_only_from_a_previous_v1_artifact(self):
        first = self.publish()
        decoded = catalog_v1.read(first, self.pub, self.verify)
        self.assertEqual(decoded["games"][0]["listing_review_id"], 11)
        # Promote a dual artifact to v1-only using the same metadata path;
        # then exercise a second listing update with no legacy files at all.
        self.base = first
        self.catalog = decoded
        self.make_artifact()
        (self.root / "store.json").write_text('{"catalog_mode": "v1-only"}')
        self.record["id"] = 12
        self.record["genre"] = "strategy"
        second = self.publish("v1-only")
        self.assertFalse((second / "catalog.json").exists())
        self.assertFalse((second / "catalog.json.sig").exists())
        self.base = second
        self.catalog = catalog_v1.read(second, self.pub, self.verify)
        self.assertEqual(self.catalog["games"][0]["genre"], "strategy")
        with tarfile.open(self.archive, "w") as archive:
            for child in self.base.iterdir():
                archive.add(child,arcname=child.name)
        self.record["id"] = 13
        self.record["title_en"] = "V1 only listing"
        third = self.publish("next")
        self.assertFalse((third / "catalog.json").exists())
        result = catalog_v1.read(third, self.pub, self.verify)
        self.assertEqual(result["games"][0]["name"]["en"], "V1 only listing")
        self.assertEqual(listing_reviews.package_integrity(result, third),
                         listing_reviews.package_integrity(decoded, first))
        self.assertEqual(listing_reviews.build_fields(result), listing_reviews.build_fields(decoded))

    def test_invalid_category_is_rejected(self):
        for value in ("RPG", "", None, 123, [], "unlisted"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "category"):
                listing_reviews.validate(dict(self.record, genre=value))

    def test_removal_and_future_builds(self):
        self.record.update(assets={},removed_assets=["icon"])
        row=json.loads((self.publish()/"catalog.json").read_text())["games"][0]
        self.assertNotIn("icon_base64",row)
        self.assertIn("cover",row)
        self.assertEqual(row["genre"], "rpg")
        records=listing_reviews.registry_with(self.registry)
        # A newer build release already contains its own reviewed listing.
        self.catalog["games"][0]["review_id"]=12
        listing_reviews.overlay(self.catalog,listing_reviews.effective_records(records),self.private,self.base,lambda _: bytes(256))
        self.assertNotIn("listing_review_id",self.catalog["games"][0])
        with self.assertRaisesRegex(ValueError,"superseded"):
            listing_reviews.overlay(self.catalog,listing_reviews.effective_records(records),self.private,self.base,
                                    lambda _: bytes(256),required="tiny")


if __name__=="__main__":
    unittest.main()
