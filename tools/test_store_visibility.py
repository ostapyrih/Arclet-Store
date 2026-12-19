import unittest

from publish import apply_store_visibility


class StoreVisibilityTest(unittest.TestCase):
    def test_only_selected_game_rows_are_hidden(self):
        keep = [{"id": "microcity"}, {"id": "store", "kind": "system"},
                {"id": "soft3d", "kind": "driver"}, {"id": "arduventure"}]
        hidden = [{"id": "test-one"}, {"id": "test-two", "kind": "game"}]
        catalog = {"date": "2026-12-19", "games": keep[:1] + hidden + keep[1:]}
        result = apply_store_visibility(catalog, {"test-one", "test-two", "store", "soft3d", "unknown"})
        self.assertEqual(result, {"date": catalog["date"], "games": keep})
        self.assertEqual(len(catalog["games"]), 6)
        self.assertEqual(apply_store_visibility(catalog, set()), catalog)
