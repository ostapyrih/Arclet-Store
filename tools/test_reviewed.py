"""Exercise reviewed native publishing with the pinned OS tools and an ABI fixture."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import reviewed
from abi_fixture import package as arc_fixture

sdk = Path(os.environ.get("ARCLET_STORE_TEST_ARCLET", Path(__file__).resolve().parents[2] / "Arclet"))
tools = sdk / "os/tools"
sys.path.insert(0, str(tools))
import arccatalog
import arcrelease


class Reviewed(unittest.TestCase):
    def test_policy_and_retry(self):
        game = "session-lab"
        blob = arc_fixture(game=game, version=0x000400, sessions=True)
        meta = dict(id=game, author="Tester", sessions=dict(max_players=4, player_create=True, relay=True, wasm=False))
        digest = hashlib.sha512(blob).hexdigest()
        record = dict(id=1,game=game,sha512=digest,title="Demo",description="",
                      compatibility=reviewed.checked_body(blob,game)[3])
        icon = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mP4z8AAAAMBAQD3A0FDAAAAAElFTkSuQmCC")
        icon_name = hashlib.sha512(icon).hexdigest()+".png"
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            arc=root/"builds"/game/(digest+".arc")
            arc.parent.mkdir(parents=True)
            arc.write_bytes(blob)
            assets=root/"assets"/game
            assets.mkdir(parents=True)
            (assets/icon_name).write_bytes(icon)
            record["assets"] = {"icon": icon_name}
            signing_key = root / "test.key"
            signing_key.write_text(bytes(range(32)).hex())
            args=SimpleNamespace(key=signing_key,cert=None,builds=root)
            registry=root/"approved.json"
            public = {}
            def publish(item):
                with patch.dict(os.environ,REVIEWED_RELEASE=json.dumps(item)), tempfile.TemporaryDirectory() as work:
                    records,packages=reviewed.prepare(registry,{}, {},args,Path(work),arcrelease.sign,public)
                    if game not in packages:
                        self.assertEqual(records[game], item)
                        return public[game]["sha512"]
                    folder,package=packages[game]
                    entry=arccatalog.entry(folder,package,"",work)
                    self.assertEqual(entry["sessions"],
                                     {k: meta["sessions"][k] for k in ("max_players", "player_create", "relay", "wasm")})
                    self.assertEqual(base64.b64decode(entry["icon_base64"]),bytes([0xE0])*256)
                    self.assertEqual(json.loads((folder/"game.json").read_text())["icon"],"icon.png")
                    self.assertEqual((folder/"icon.png").read_bytes(),icon)
                    self.assertEqual(package.read_bytes()[:-72],reviewed.checked_body(blob,game)[0])
                    reviewed.annotate_catalog_game(entry, item)
                    public[game] = entry
                    registry.write_text(json.dumps(records))
                    return entry["sha512"]

            self.assertEqual(publish(record),publish(record))
            approved=registry.read_bytes()
            with self.assertRaises(ValueError):
                publish(dict(record,title="changed"))
            with self.assertRaises(ValueError):
                publish(dict(record,id=2))
            arc.write_bytes(blob[:-1])
            with self.assertRaises(ValueError):
                publish(dict(record,id=2))
            self.assertEqual(registry.read_bytes(),approved)

            # A reviewed listing owns its cover and icon, so absent slots remove old ones.
            arc.write_bytes(blob)
            existing = dict(meta,version="0.3.0",cover="old.png",icon="old.png",kind="game")
            with tempfile.TemporaryDirectory() as work:
                (folder,package),version = reviewed.materialize(
                    dict(record,assets={}),root,Path(work),signing_key,None,
                    arcrelease.sign,original=(Path("."),existing))
                stored=json.loads((folder/"game.json").read_text())
                self.assertNotIn("cover",stored)
                self.assertNotIn("icon",stored)
                self.assertEqual(version,(0,4,0))


if __name__=="__main__":
    unittest.main()
