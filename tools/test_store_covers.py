import tempfile
import unittest
from pathlib import Path

from publish import add_store_covers
from catalog_v1 import PUBLIC_BASE


class StoreCovers(unittest.TestCase):
    def test_artwork_is_copied_and_referenced(self):
        with tempfile.TemporaryDirectory() as work:
            site = Path(work)
            game = {"id": "arduventure", "version": "1.0.2"}
            add_store_covers(site, {"games": [game]}, PUBLIC_BASE)
            self.assertEqual(game["cover"], PUBLIC_BASE + "games/arduventure/store-cover.svg")
            self.assertIn(b"unofficial Arclet port", (site / "games/arduventure/store-cover.svg").read_bytes())
            self.assertEqual(game["version"], "1.0.2")

    def test_publisher_cover_and_reviewed_removal_win(self):
        with tempfile.TemporaryDirectory() as work:
            site = Path(work)
            publisher = {"id": "arduventure", "cover": "games/arduventure/cover.png"}
            removal = {"id": "arduventure", "listing_review_id": 25}
            unrelated = {"id": "microcity"}
            add_store_covers(site, {"games": [publisher, removal, unrelated]}, PUBLIC_BASE)
            self.assertEqual(publisher["cover"], "games/arduventure/cover.png")
            self.assertNotIn("cover", removal)
            self.assertNotIn("cover", unrelated)
            self.assertFalse(any(site.iterdir()))
