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
            unrelated = {"id": "not-in-the-art-library"}
            add_store_covers(site, {"games": [publisher, removal, unrelated]}, PUBLIC_BASE)
            self.assertEqual(publisher["cover"], "games/arduventure/cover.png")
            self.assertNotIn("cover", removal)
            self.assertNotIn("cover", unrelated)
            self.assertFalse(any(site.iterdir()))

    def test_exact_prior_covers_are_replaced_without_overwriting_new_uploads(self):
        with tempfile.TemporaryDirectory() as work:
            site = Path(work)
            game = {"id": "microcity", "cover": "games/microcity/cover.png", "review_id": 3}
            add_store_covers(site, {"games": [game]}, PUBLIC_BASE)
            self.assertEqual(game["cover"], PUBLIC_BASE + "games/microcity/store-cover.svg")
            self.assertEqual(game["review_id"], 3)
            uploaded = {"id": "microcity", "cover": "listing-media/microcity/99/cover.png", "listing_review_id": 99}
            add_store_covers(site, {"games": [uploaded]}, PUBLIC_BASE)
            self.assertEqual(uploaded["cover"], "listing-media/microcity/99/cover.png")
            removed = {"id": "microcity", "listing_review_id": 100}
            add_store_covers(site, {"games": [removed]}, PUBLIC_BASE)
            self.assertNotIn("cover", removed)

    def test_text_review_carrying_original_build_art_preserves_editorial_cover(self):
        from publish import ORIGINAL_COVER_RELEASES
        with tempfile.TemporaryDirectory() as work:
            path = "listing-media/microcity/40/cover.png"
            review, image = ORIGINAL_COVER_RELEASES["microcity"]
            game = {"id": "microcity", "review_id": review, "listing_review_id": 40, "cover": path}
            listing = {"id": 40, "assets": {"cover": image}}
            add_store_covers(Path(work), {"games": [game]}, PUBLIC_BASE, {"microcity": listing})
            self.assertEqual(game["cover"], PUBLIC_BASE + "games/microcity/store-cover.svg")
            game["cover"] = path
            listing["assets"]["cover"] = "new-image.png"
            add_store_covers(Path(work), {"games": [game]}, PUBLIC_BASE, {"microcity": listing})
            self.assertEqual(game["cover"], path)
