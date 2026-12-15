"""Verify the display defaults never change download bytes or approved media."""

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import legacy_icons
import listing_reviews
import publish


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
            for game, review in legacy_icons.BOUNDARIES.items():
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

            publish.write_site(work, catalog, key=None, cert=None, sign=sign, mode="dual")
            wire = (site / "catalog.json").read_bytes()
            out = json.loads(wire)
            self.assertIn(wire, messages)
            self.assertEqual((site / "catalog.json.sig").read_bytes(), b"signed")
            self.assertEqual(listing_reviews.package_integrity(out, site), expected)
            self.assertEqual(listing_reviews.build_fields(out), build)
            self.assertEqual([row["icon_base64"] for row in out["games"]],
                             [legacy_icons.default_icon(row["id"]) for row in out["games"]])

    def test_fallback_does_not_replace_or_resurrect(self):
        catalog = {"games": [
            {"id": "ardubreakout", "icon_base64": "approved"},
            {"id": "arduventure", "listing_review_id": 8},
            {"id": "microcity", "review_id": 4},
            {"id": "tinydungeon", "review_id": 5},
            {"id": "j2me", "kind": "system"},
        ]}
        legacy_icons.seed(catalog, {"arduventure": {"id": 8, "removed_assets": ["icon"]}})
        self.assertEqual([row.get("icon_base64") for row in catalog["games"]],
                         ["approved", None, None, legacy_icons.default_icon("tinydungeon"), None])
