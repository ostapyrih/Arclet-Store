"""Frozen Store packages are reused without a legacy SDK or Actions artifact."""
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch
import tempfile
from types import SimpleNamespace
import unittest

import catalog_v1 as v1
import listing_reviews
import published_baseline as baseline
import publish
import reviewed
from test_catalog_v1 import ROOT, game, sign, verify
from abi_fixture import package as fixture


class PublishedBaseline(unittest.TestCase):
    def fixture(self):
        # Use a valid historical container, unchanged when frozen. Real
        # production signatures and package hashes get checked on live restore.
        old_artifact = fixture(sdk=(0, 1, 12))
        digest = hashlib.sha512(old_artifact).hexdigest()
        row = game(1, size=len(old_artifact), sha512=digest, review_id=7,
                   listing_review_id=12, build_sha512="e"*128, downloads={})
        files = {f"v1/{name}": body for name, body in
                 v1.documents(dict(format=0, date="2026-12-16", games=[row])).items()}
        files.update({name+".sig": sign(data, None) for name, data in tuple(files.items())})
        files.update({"games/game-1.arc": old_artifact, "games/game-1/cover.png": b"art",
                      "games/game-1/screen.jpg": b"shot", "index.html": b"<p>Store</p>", "motd.txt": b"Arclet", "favicon.svg": b"<svg/>"})
        return row, files

    def test_exact_frozen_catalog_and_packages(self):
        row, files = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"candidate"
            cat = baseline.restore_live(out, ROOT, verify, lambda path, _: files[path], site_shell=True)
            record = dict(id=7, game="game-1", sha512=row["build_sha512"], title="Retained", description="")
            registry = Path(tmp)/"reviews.json"
            registry.write_text(json.dumps({"game-1":record}))
            args = SimpleNamespace(key=None, cert=None, builds=None)
            # Inspection and retesting use the already signed public package,
            # not a read path that accepts arbitrary old SDK input.
            with patch.dict(os.environ, REVIEWED_RELEASE=""), patch("reviewed.materialize") as materialize:
                entries, packages = reviewed.prepare(
                    registry, {}, {}, args, out, sign, {"game-1":cat["games"][0]})
            materialize.assert_not_called()
            self.assertEqual(entries, {"game-1":record})
            self.assertEqual(packages, {})
            with patch.dict(os.environ, REVIEWED_RELEASE=""):
                with self.assertRaisesRegex(ValueError, "missing from signed Pages"):
                    reviewed.prepare(registry, {}, {}, args, out, sign, {})
            for name in ("catalog.json", "catalog.json.sig"):
                (out/name).write_bytes(b"retired endpoint")
            baseline.convert_to_v1(out)
            self.assertEqual({str(p.relative_to(out)):p.read_bytes() for p in out.rglob("*") if p.is_file()},files)
            self.assertEqual(v1.read(out, ROOT, verify), cat)

    def test_declared_new_review_cannot_copy_retired_package(self):
        row, files = self.fixture()
        bytes_ = files["games/game-1.arc"]
        with tempfile.TemporaryDirectory() as tmp:
            site=Path(tmp)/"baseline"
            public=baseline.restore_live(site,ROOT,verify,lambda path, _:files[path])
            registry=Path(tmp)/"registry.json"
            args=SimpleNamespace(key=None,cert=None,builds=Path(tmp))
            record=dict(id=8,game="test-game",sha512=hashlib.sha512(bytes_).hexdigest(),title="New",description="")
            saved=Path(tmp)/"builds"/record["game"]/(record["sha512"]+".arc")
            saved.parent.mkdir(parents=True)
            saved.write_bytes(bytes_)
            with patch.dict(os.environ,REVIEWED_RELEASE=json.dumps(record)):
                with self.assertRaisesRegex(ValueError,"require Arclet SDK 0.2.0"):
                    reviewed.prepare(registry,{}, {},args,site,sign,{row["id"]:public["games"][0]})
            self.assertFalse(registry.exists())

    def test_listing_only_keeps_frozen_signed_artifact(self):
        row, files = self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"candidate"
            cat = baseline.restore_live(out, ROOT, verify, lambda path, _: files[path])
            fields = listing_reviews.build_fields(cat)
            hashes = listing_reviews.package_integrity(cat, out)
            record = dict(id=19, kind="listing", game=row["id"], title="Updated",
                          title_en="Updated", description="", description_en="", assets={}, removed_assets=[])
            registry = listing_reviews.registry_with(Path(tmp)/"listings.json", record)
            with patch("reviewed.checked_body") as read_upload:
                listing_reviews.overlay(cat, listing_reviews.effective_records(registry),
                                        Path(tmp), out, None, required=row["id"])
                read_upload.assert_not_called()
            self.assertEqual(cat["games"][0]["listing_review_id"], 19)
            self.assertEqual(listing_reviews.build_fields(cat), fields)
            self.assertEqual(listing_reviews.package_integrity(cat, out), hashes)
            self.assertEqual((out/"games/game-1.arc").read_bytes(), files["games/game-1.arc"])

    def test_regeneration_retires_only_checkpoint_metadata(self):
        row, files = self.fixture()
        policy = dict(max_players=4, player_create=True, relay=True, wasm=False)
        row2 = game(2, size=row["size"], sha512=row["sha512"], review_id=8, downloads={})
        original = dict(format=0, date="2026-12-16", games=[
            dict(row, sessions=dict(policy, save=False)),
            dict(row2, sessions=dict(policy, save=True)),
        ])
        for name, body in v1.documents(original).items():
            files[f"v1/{name}"] = body
            files[f"v1/{name}.sig"] = sign(body, None)
        for name in ("games/game-1.arc", "games/game-1/cover.png", "games/game-1/screen.jpg"):
            files[name.replace("game-1", "game-2")] = files[name]
        for mode in ("v1-only", "dual"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)/"candidate"
                cat = baseline.restore_live(out, ROOT, verify, lambda path, _: files[path])
                self.assertEqual([g["sessions"]["save"] for g in cat["games"]], [False, True])
                old_revision = json.loads((out/"v1/index.json").read_bytes())["revision"]
                hashes = listing_reviews.package_integrity(cat, out)
                publish.write_site(out, cat, None, None, sign, mode=mode)
                live = v1.read(out, ROOT, verify)
                self.assertEqual([g["sessions"] for g in live["games"]], [policy, policy])
                self.assertNotEqual(json.loads((out/"v1/index.json").read_bytes())["revision"], old_revision)
                self.assertEqual(listing_reviews.package_integrity(live, out), hashes)
                for name, body in files.items():
                    if name.startswith("games/"):
                        self.assertEqual((out / name).read_bytes(), body)
                if mode == "dual":
                    legacy = json.loads((out/"catalog.json").read_bytes())
                    self.assertEqual([g["sessions"] for g in legacy["games"]], [policy, policy])

    def test_missing_or_damaged_remote_input_fails_closed(self):
        _,files=self.fixture()
        for bad in ["v1/index.json.sig","games/game-1.arc"]:
            with self.subTest(path=bad), tempfile.TemporaryDirectory() as tmp:
                changed=dict(files)
                changed[bad]=b"not the verified input"
                with self.assertRaisesRegex(ValueError,"signature|hash mismatch"):
                    baseline.restore_live(Path(tmp)/"failed",ROOT,verify,lambda path, _:changed[path])
