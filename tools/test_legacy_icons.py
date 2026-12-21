"""Verify the display defaults never change download bytes or approved media."""

import base64
import hashlib
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

import catalog_v1
import legacy_icons
import listing_reviews
import publish
from test_catalog_v1 import ROOT, game, sign, verify


class LegacyIcons(unittest.TestCase):
    def test_exact_rgb332_size_and_distinct_icons(self):
        values = {legacy_icons.default_icon(game) for game in legacy_icons.ART}
        self.assertEqual(len(values), 4)
        for value in values:
            pixels = base64.b64decode(value)
            self.assertEqual(len(pixels), 256)
            self.assertGreaterEqual(len(set(pixels)), 6)

    def test_signing_defaults_preserves_build_and_hashes(self):
        with tempfile.TemporaryDirectory() as work:
            site = Path(work)
            (site / "games").mkdir()
            binary = b"existing signed .arc"
            assets = []
            for game in legacy_icons.ART:
                review = 100
                url = f"games/{game}.arc"
                (site / url).write_bytes(binary)
                assets.append(dict(id=game, review_id=review, name={"en": game}, version="1.0.0",
                                   url=url, size=len(binary), sha512=hashlib.sha512(binary).hexdigest()))
            catalog = dict(games=assets, date="2026-12-15")
            expected = listing_reviews.package_integrity(catalog, site)
            build = listing_reviews.build_fields(catalog)
            messages = []

            def sign(data, _key):
                messages.append(data)
                return b"signed"

            publish.write_site(work, catalog, key=None, cert=None, sign=sign)
            index = json.loads((site / "v1/index.json").read_bytes())
            details = site / "v1" / index["revision"] / "games"
            out = dict(games=[])
            for row in assets:
                detail = details / (row["id"] + ".json")
                wire = detail.read_bytes()
                self.assertIn(wire, messages)
                self.assertEqual(detail.with_suffix(".json.sig").read_bytes(), b"signed")
                out["games"].append(json.loads(wire)["game"])
            for row in assets:
                row["url"] = catalog_v1.absolute_url(row["url"], catalog_v1.PUBLIC_BASE)
            build = listing_reviews.build_fields(dict(games=assets))
            self.assertFalse((site / "catalog.json").exists())
            self.assertFalse((site / "v2").exists())
            self.assertEqual(listing_reviews.package_integrity(out, site), expected)
            self.assertEqual(listing_reviews.build_fields(out), build)
            self.assertEqual([row["icon_base64"] for row in out["games"]],
                             [legacy_icons.default_icon(row["id"]) for row in out["games"]])

    def test_fallback_does_not_replace_or_resurrect(self):
        catalog = {"games": [
            {"id": "ardubreakout", "icon_base64": "approved"},
            {"id": "arduventure", "listing_review_id": 8},
            {"id": "microcity", "review_id": 104},
            {"id": "tinydungeon", "review_id": 5},
            {"id": "j2me", "kind": "system"},
        ]}
        legacy_icons.seed(catalog, {"arduventure": {"id": 8, "removed_assets": ["icon"]}})
        self.assertEqual([row.get("icon_base64") for row in catalog["games"]],
                         ["approved", None, legacy_icons.default_icon("microcity"), legacy_icons.default_icon("tinydungeon"), None])

    def test_icon_only_replays_signed_pages_and_keeps_all_non_catalog_bytes(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            site = folder / "source"
            (site / "games").mkdir(parents=True)
            rows = []
            for n, game_id in enumerate(sorted(legacy_icons.ART), 1):
                package = f"old signed package {game_id}".encode()
                (site / f"games/{game_id}.arc").write_bytes(package)
                cover = f"games/{game_id}/cover.png"
                image = site / cover
                image.parent.mkdir()
                image.write_bytes(b"untouched cover")
                rows.append(game(n, id=game_id, review_id=100+n, url=f"games/{game_id}.arc",
                                 cover=cover, screenshots=[], downloads={}, size=len(package),
                                 sha512=hashlib.sha512(package).hexdigest()))
            (site / "index.html").write_bytes(b"untouched index")
            catalog_v1.write(site, dict(date="2026-12-19", games=rows), None, b"", sign)
            before = catalog_v1.read(site, ROOT, verify)
            archive = folder / "pages.tar"
            with tarfile.open(archive, "w") as tar:
                tar.add(site, arcname=".")
            out = folder / "out"
            suppressed = {"arduventure": {"removed_assets": ["icon"]},
                          "ardubreakout": {"assets": {"icon": "publisher-owned.png"}}}
            added = publish.restore_legacy_icons(archive, out, ROOT, verify, None, b"", sign, suppressed)
            self.assertEqual(added, {"microcity", "tinydungeon"})
            after = catalog_v1.read(out, ROOT, verify)
            for record in after["games"]:
                if record["id"] in added:
                    self.assertEqual(record.pop("icon_base64"), legacy_icons.default_icon(record["id"]))
            self.assertEqual(after, before)
            for original in site.rglob("*"):
                rel = original.relative_to(site)
                if original.is_file() and rel.parts[0] != "v1":
                    self.assertEqual(original.read_bytes(), (out / rel).read_bytes())
            with self.assertRaisesRegex(ValueError, "fresh output"):
                publish.restore_legacy_icons(archive, out, ROOT, verify, None, b"", sign, {})
