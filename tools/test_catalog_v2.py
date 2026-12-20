"""Legacy Store compatibility plus the opt-in v2 publisher contract."""

from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import archive_job
import catalog_v1 as v1
import catalog_v2 as v2
import legacy_icons
import listing_reviews
import publish
import published_baseline as baseline
import reviewed
from abi_fixture import package as arc_fixture
from test_archived_source import ISSUER_HOST, NETWORK_HOST, mock_workload
from test_catalog_v1 import ROOT, DRIVER, game, sign, verify


def trees(site, version):
    root = Path(site, version)
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*") if p.is_file()}


class ModernCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.legacy = dict(format=0, date="2026-12-15", games=[game(1), game(2, kind="system"),
                           game(3, kind="driver", driver=DRIVER)])

    def test_v2_off_has_identical_v1_files(self):
        expected, actual = self.root / "before", self.root / "after"
        expected.mkdir()
        actual.mkdir()
        v1.write(expected, self.legacy, None, b"", sign)
        publish.write_catalogs(actual, self.legacy, None, b"", sign, v1.PUBLIC_BASE)
        self.assertEqual(trees(actual, "v1"), trees(expected, "v1"))
        self.assertFalse((actual / "v2").exists())

    def test_legacy_is_exact_projection_and_v2_keeps_final_sizes(self):
        site = self.root
        catalog = dict(self.legacy, games=self.legacy["games"] + [
            game(4, size=v2.MAX_LEGACY_PACKAGE),
            game(5, size=v2.MAX_GAME_PACKAGE),
            game(6, downloads={"esp32s3": {"url":"games/game-6-s3.arc",
                  "size":v2.MAX_LEGACY_PACKAGE+1, "sha512":"c"*128}}),
        ])
        publish.write_catalogs(site, catalog, None, b"", sign, v1.PUBLIC_BASE, include_v2=True)
        self.assertEqual(json.loads((site / "v1/index.json").read_bytes())["format"], 1)
        self.assertEqual(json.loads((site / "v2/index.json").read_bytes())["format"], 2)
        old = {row["id"]: row for row in v1.read(site, ROOT, verify)["games"]}
        modern = {row["id"]: row for row in v2.read(site, ROOT, verify)["games"]}
        self.assertEqual(set(old), {"game-1","game-2","game-3","game-4"})
        self.assertEqual(modern["game-5"]["size"], 134217728)
        self.assertEqual(modern["game-6"]["downloads"]["esp32s3"]["size"], 16000000)
        self.assertEqual(modern["game-4"], old["game-4"])
        self.assertFalse(any("game-5" in path or "game-6" in path for path in trees(site, "v1")))
        self.assertEqual(baseline.read_site(site, ROOT, verify), v2.read(site, ROOT, verify))

    def test_icon_maintenance_retains_large_binary_and_v2(self):
        old = self.root / "source"
        (old/"games").mkdir(parents=True)
        rows = []
        for n,gid in enumerate(sorted(legacy_icons.ART)):
            path=f"games/{gid}.arc"
            data=b"legacy package"
            (old/path).write_bytes(data)
            row=game(n,id=gid,url=path,size=len(data),sha512=hashlib.sha512(data).hexdigest(),
                     downloads={},screenshots=[])
            row.pop("cover")
            rows.append(row)
        path="games/modern-only.arc"
        with (old/path).open("wb") as file:
            file.truncate(16_000_000)
        with (old/path).open("rb") as file:
            digest=hashlib.file_digest(file,"sha512").hexdigest()
        row=game(5,id="modern-only",url=path,size=16_000_000,sha512=digest,downloads={},screenshots=[])
        row.pop("cover")
        catalog=dict(format=0,date="2026-12-19",games=rows+[row])
        publish.write_catalogs(old,catalog,None,b"",sign,v1.PUBLIC_BASE,include_v2=True)
        archive=self.root/"pages.tar"
        with tarfile.open(archive,"w") as tar:
            tar.add(old,arcname=".")
        out=self.root/"restored"
        self.assertEqual(publish.restore_legacy_icons(archive,out,ROOT,verify,None,b"",sign,{}),
                         set(legacy_icons.ART))
        self.assertNotIn("modern-only",{row["id"] for row in v1.read(out,ROOT,verify)["games"]})
        modern=v2.read(out,ROOT,verify)
        self.assertEqual(listing_reviews.package_integrity(modern,out)[path],digest)
        self.assertEqual(next(row["size"] for row in modern["games"] if row["id"]=="modern-only"),16_000_000)

    def test_real_limits_and_explicit_opt_in(self):
        for row in (game(0, size=v2.MAX_GAME_PACKAGE+1),
                    game(0, downloads={"esp32s3":{"url":"games/game-0-s3.arc",
                        "size":v2.MAX_GAME_PACKAGE+1,"sha512":"a"*128}}),
                    game(0, kind="system", size=v2.MAX_LEGACY_PACKAGE+1),
                    game(0, kind="driver", driver=DRIVER, size=v2.MAX_LEGACY_PACKAGE+1),
                    game(0, size=True)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "signed package"):
                v2.validate(dict(self.legacy, games=[row]))
        with self.assertRaisesRegex(ValueError,"explicitly enabled"):
            publish.write_catalogs(self.root, dict(self.legacy, games=[game(4,size=16_000_000)]),
                                   None, b"", sign, v1.PUBLIC_BASE)

    def test_replacing_a_short_source_signature_can_exceed_the_final_limit(self):
        raw=arc_fixture()
        digest=hashlib.sha512(raw).hexdigest()
        private=self.root/"private"
        source=private/"builds/test-game"/(digest+".arc")
        source.parent.mkdir(parents=True)
        source.write_bytes(raw)
        cert=self.root/"fixture.cert"
        cert.write_bytes(bytes(128))
        record=dict(id=1,game="test-game",sha512=digest,title="Fixture",description="",
                    compatibility=reviewed.checked_body(raw,"test-game")[3])
        with patch.object(reviewed,"MAX_GAME_PACKAGE",len(raw)):
            def never_sign(*_):
                self.fail("over-limit reviewed build reached the signer")
            with self.assertRaisesRegex(ValueError,"final signed package"):
                reviewed.materialize(record,private,self.root,None,cert,never_sign)

    def test_archived_review_rejects_non_streamed_and_under_accounted_native_bytes(self):
        blob = bytearray(arc_fixture(signed=False))
        _,_,_,_,_,table,_,_ = reviewed.HEADER.unpack_from(blob)
        data = len(blob)
        blob[table+3] = 3
        struct.pack_into("<I",blob,table+16,80)
        blob += struct.pack("<4sIII",b"XIP2",80,64,80) + bytes(64) + b"ARSG" + bytes(68)
        self.assertEqual(reviewed.checked_body(blob,"test-game",require_streamed=True)[0], blob[:-72])
        for index, replacement, problem in [
            (table+3,1,"requires streamed"),
            (table+1,1,"segment flags"),
            (data,0,"requires streamed"),
            (data+8,65,"resource bounds"),
        ]:
            with self.subTest(index=index):
                bad = bytearray(blob)
                bad[index] = replacement
                with self.assertRaisesRegex(ValueError,problem):
                    reviewed.checked_body(bad,"test-game",require_streamed=True)
        with patch.object(reviewed,"GIT_SOURCE_MAX",len(blob)-65):
            with self.assertRaisesRegex(ValueError,"above the Git limit"):
                reviewed.checked_body(blob,"test-game",require_streamed=True)

    def test_absence_is_the_only_valid_live_fallback(self):
        binary = b"fixture"
        row = game(1,size=len(binary),sha512=hashlib.sha512(binary).hexdigest(),
                   cover="listing-media/game-1/22/cover.png",screenshots=[],downloads={})
        files={"games/game-1.arc":binary,"listing-media/game-1/22/cover.png":b"image"}
        def fetch(path, _limit):
            if path not in files:
                raise HTTPError(path,404,"fixture missing",None,None)
            return files[path]
        catalog = dict(self.legacy,games=[row])
        for version in (1,2):
            new={f"v{version}/{path}":value for path,value in v1.documents(catalog,protocol=version).items()}
            files.update(new)
            files.update({path+".sig":sign(value,None) for path,value in new.items()})
            # Initially a pre-v2 store can be restored. On the second pass
            # every v2 child and signature is required, not just its index.
            restored = baseline.restore_live(self.root/f"restored-{version}",ROOT,verify,fetch,prefer_v2=True)
            self.assertEqual(restored["games"][0]["id"],"game-1")
        files["v2/index.json.sig"]=b"bad"
        with self.assertRaisesRegex(ValueError,"signature"):
            baseline.restore_live(self.root/"bad-signature",ROOT,verify,fetch,prefer_v2=True)
        del files["v2/index.json.sig"]
        with self.assertRaises(HTTPError):
            baseline.restore_live(self.root/"missing-signature",ROOT,verify,fetch,prefer_v2=True)
        files["v2/index.json.sig"]=sign(files["v2/index.json"],None)
        changed = dict(catalog,games=[dict(row,genre="adventure")])
        new={f"v1/{path}":value for path,value in v1.documents(changed).items()}
        files.update(new)
        files.update({path+".sig":sign(value,None) for path,value in new.items()})
        with self.assertRaisesRegex(ValueError,"projection"):
            baseline.restore_live(self.root/"mismatched-projection",ROOT,verify,fetch,prefer_v2=True)


@unittest.skipUnless(os.environ.get("ARCLET_STORE_TEST_LARGE") == "1", "opt-in 128 MiB filesystem/signing fixture")
class ExactSizePublish(unittest.TestCase):
    def test_reviewed_full_cli_signs_at_exact_ceiling_and_preserves_legacy(self):
        self.publish_fixture(archived=False)

    def test_archived_review_full_cli_uses_oidc_and_signs_at_exact_ceiling(self):
        self.publish_fixture(archived=True)

    def test_reusable_job_cli_carries_verified_system_driver_and_unrelated_games(self):
        self.publish_fixture(archived=True,reusable=True)

    def publish_fixture(self, *, archived, reusable=False):
        sdk = Path(os.environ["ARCLET_SDK"]).resolve()
        os_tools = sdk / "os/tools"
        tools = os_tools if os_tools.is_dir() else sdk / "sdk/tools"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_sdk = root / "arclet"
            (fake_sdk / "os").mkdir(parents=True)
            (fake_sdk / "os/tools").symlink_to(tools,target_is_directory=True)
            (fake_sdk / "keys").mkdir()
            sys.path.insert(0,str(tools))
            self.addCleanup(sys.path.remove,str(tools))
            import arckeys
            import arcrelease
            import ed25519
            root_key, store_key = root/"test-root.key",root/"test-store.key"
            seed = bytes(range(32))
            root_key.write_text(seed.hex())
            store_seed = bytes(reversed(seed))
            store_key.write_text(store_seed.hex())
            root_pub = ed25519.public_key(seed)
            (fake_sdk/"keys/project.pub").write_text(root_pub.hex())
            store_pub = root/"test-store.pub"
            store_pub.write_text(ed25519.public_key(store_seed).hex())
            store_cert = root/"test-store.cert"
            arckeys.cert(root_key,store_pub,"store",store_cert)
            cert = store_cert.read_bytes()
            # Seed a legitimate old v1-only Pages artifact. This temporary
            # Store has no system app source, so no PlatformIO/remote use.
            original = b"existing reviewed game"
            old_site = root/"deployed"
            (old_site/"games").mkdir(parents=True)
            old_file = "games/game-1.arc"
            (old_site/old_file).write_bytes(original)
            old_digest = hashlib.sha512(original).hexdigest()
            old = game(1,size=len(original),sha512=old_digest,downloads={},screenshots=[],review_id=11,
                       build_sha512="e"*128)
            old.pop("cover")
            old_packages = {old_file: original}
            rows = [old]
            if reusable:
                for index, kind in [(2,"system"),(3,"driver"),(4,"game")]:
                    rel=f"games/game-{index}.arc"
                    data=f"existing signed {kind}".encode()
                    (old_site/rel).write_bytes(data)
                    row=game(index,kind=kind, size=len(data), url=rel, sha512=hashlib.sha512(data).hexdigest(),
                             downloads={},screenshots=[],**({"driver": DRIVER} if kind=="driver" else {}))
                    row.pop("cover")
                    old_packages[rel]=data
                    rows.append(row)
            old_catalog=dict(format=0,date="2026-12-18",games=rows)
            v1.write(old_site,old_catalog,store_key,cert,arcrelease.sign)
            archive=root/"previous.tar"
            with tarfile.open(archive,"w") as tar:
                for path in old_site.iterdir():
                    tar.add(path,arcname=path.name)

            project = "large-fixture"
            base = bytearray(arc_fixture(game=project,min_os=(0,2,8),signed=False))
            _,_,_,_,_,table,_,_=reviewed.HEADER.unpack_from(base)
            body_end = v2.MAX_GAME_PACKAGE-len(cert)-72
            base[table+3] = 3  # actual streamed native resource mode (XIP2)
            data_size = body_end-len(base)
            struct.pack_into("<I",base,table+16,data_size)
            limit = data_size & ~15
            base.extend(struct.pack("<4sIII",b"XIP2",limit,limit-16,limit))
            dev_key, dev_pub, dev_cert = root/"dev.key", root/"dev.pub", root/"dev.cert"
            dev_seed = b"\x19" * 32
            dev_key.write_text(dev_seed.hex())
            dev_pub.write_text(ed25519.public_key(dev_seed).hex())
            arckeys.cert(root_key,dev_pub,"fixture",dev_cert)
            source_cert = dev_cert.read_bytes()
            # Reproduce the Network archive contract: true file-backed resource
            # bytes, signed with a fixture publisher key before Store re-signs.
            package = root/"upload.arc"
            with package.open("w+b") as file:
                file.write(base)
                file.write(b"front of source resources")
                file.seek(body_end-4096)
                file.write(b"end of source resources")
                file.seek(body_end)
                file.write(source_cert)
                file.seek(0)
                official_source = file.read()
                file.write(arcrelease.sign(official_source,dev_key))
            del official_source
            with package.open("rb") as file:
                source_digest=hashlib.file_digest(file,"sha512").hexdigest()
            private=root/"private"
            staged=private/"builds"/project/f"{source_digest}.arc"
            staged.parent.mkdir(parents=True)
            if not archived:
                package.rename(staged)

            # A reusable archive release never runs the mutable OS builder,
            # even if a configured regular source could not be checked out.
            (root/"store.json").write_text(json.dumps(dict(
                games=["arclet:must-not-touch-system"] if reusable else [], catalog_v2=True,
                unlisted_games=["game-4"] if reusable else [])))
            (root/"motd.txt").write_text("Fixture")
            shutil.copyfile(Path(publish.HERE,"favicon.svg"),root/"favicon.svg")
            saved = dict(id=11,game=old["id"],sha512=old["build_sha512"],title="Retained",description="")
            (root/"reviewed-releases.json").write_text(json.dumps({old["id"]:saved}))
            record=dict(id=14,game=project,sha512=source_digest,title="Large fixture",description="test",
                        compatibility=dict(sdk_version="0.2.0",min_system="0.2.8",min_system_floor="0.2.0",
                            permissions=[],manifest=base[reviewed.HEADER.size:table].hex()))
            site=root/"result"
            argv=["publish.py","--arclet",str(fake_sdk),"--out",str(site),"--key",str(store_key),
                  "--cert",str(store_cert),"--builds",str(private),"--published-base",str(archive)]
            # Exercise the actual publish.py entry point. The archive is not
            # present in private Git, only in the HTTPS fixture. An initial
            # API 409 verifies registration-race retry.
            workload = mock_workload(root, package, record, status=[409]) if archived else nullcontext()
            env=dict(REVIEWED_RELEASE=json.dumps(record), ARCLET_STORE_ARCHIVED_SOURCE_BYTES="")
            entry=publish.main
            if reusable:
                caller=root/"caller-state"; caller.mkdir()
                (root/"reviewed-releases.json").replace(caller/"reviewed-releases.json")
                (caller/"reviewed-listings.json").write_text("{}")
                event=root/"original-event"
                event.write_text(json.dumps(dict(inputs=dict(release=json.dumps(record),
                                    archived_source_bytes=str(package.stat().st_size),restore_legacy_icons="false"))))
                env.update(REVIEWED_RELEASE="malicious external argument must not be used",GITHUB_EVENT_PATH=str(event))
                argv=["archive_job.py","--state",str(caller),*argv[1:]]
                entry=archive_job.main
            with patch.object(publish,"HERE",str(root)),patch.object(sys,"argv",argv), \
                 patch.dict(os.environ,env), workload as calls:
                entry()
            if archived:
                self.assertEqual([host for host, _, _ in calls], [ISSUER_HOST,NETWORK_HOST,NETWORK_HOST])
                self.assertFalse(staged.exists())
            legacy=v1.read(site,root_pub,ed25519.verify)
            modern=v2.read(site,root_pub,ed25519.verify)
            self.assertEqual({row["id"] for row in legacy["games"]},{row["id"] for row in rows})
            for path, data in old_packages.items():
                self.assertEqual((site/path).read_bytes(),data)
            for original_row in rows:
                retained = next(row for row in modern["games"] if row["id"]==original_row["id"])
                self.assertEqual(retained["sha512"],original_row["sha512"])
            result=next(row for row in modern["games"] if row["id"]==project)
            self.assertEqual((result["size"],result["build_sha512"],result["review_id"]),
                             (v2.MAX_GAME_PACKAGE,source_digest,14))
            self.assertNotEqual(result["sha512"],source_digest)
            final_path=site/baseline.asset_name(result["url"],v1.PUBLIC_BASE)
            final=final_path.read_bytes()
            # A package signs its body plus the certificate; detached catalog
            # signatures sign JSON alone. Verify the actual package envelope.
            self.assertEqual(final[-200:-72],cert)
            self.assertTrue(ed25519.verify(root_pub,cert[:64],cert[64:]))
            store_key_bytes=cert[8:40]
            self.assertEqual(final[-72:-64],b"ARSG"+store_key_bytes[:4])
            self.assertTrue(ed25519.verify(store_key_bytes,final[:-72],final[-64:]))
            self.assertEqual(hashlib.sha512(final).hexdigest(),result["sha512"])
            self.assertEqual(final[len(base):len(base)+len(b"front of source resources")],b"front of source resources")
            self.assertEqual(final[body_end-4096:body_end-4096+len(b"end of source resources")],b"end of source resources")
