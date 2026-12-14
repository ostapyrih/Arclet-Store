"""Run after building sdk/examples/session-lab in the sibling Arclet checkout."""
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

sdk = Path(__file__).resolve().parents[2] / "Arclet"
sys.path.insert(0,str(sdk/"sdk/tools"))
import arccatalog
import arcrelease


class Reviewed(unittest.TestCase):
    def test_policy_and_retry(self):
        blob = (sdk/"build/games/session-lab.arc").read_bytes()
        meta = json.loads((sdk/"sdk/examples/session-lab/game.json").read_text())
        game = meta["id"]
        digest = hashlib.sha512(blob).hexdigest()
        record = dict(id=1,game=game,sha512=digest,title="Demo",description="")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            arc=root/"builds"/game/(digest+".arc")
            arc.parent.mkdir(parents=True)
            arc.write_bytes(blob)
            args=SimpleNamespace(key=sdk/"keys/dev.key",cert=None,builds=root)
            registry=root/"approved.json"
            def publish(item):
                with patch.dict(os.environ,REVIEWED_RELEASE=json.dumps(item)), tempfile.TemporaryDirectory() as work:
                    records,packages=reviewed.prepare(registry,{}, {},args,Path(work),arcrelease.sign)
                    folder,package=packages[game]
                    entry=arccatalog.entry(folder,package,"",work)
                    self.assertEqual(entry["sessions"],meta["sessions"])
                    self.assertEqual(package.read_bytes()[:-72],reviewed.checked_body(blob,game)[0])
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


if __name__=="__main__":
    unittest.main()
