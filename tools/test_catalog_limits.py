"""Canonical Store limits and end-to-end publishing with archived sources."""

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
from package_limits import MAX_ARC_BYTES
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


class CanonicalCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.catalog = dict(format=0, date="2026-12-15", games=[game(1), game(2, kind="system"),
                           game(3, kind="driver", driver=DRIVER)])

    def test_only_canonical_v1_keeps_large_games_and_variants(self):
        site = self.root
        catalog = dict(self.catalog, games=self.catalog["games"] + [
            game(4, size=15_999_999),
            game(5, size=(128 << 20) + 1),
            game(6, downloads={"esp32s3": {"url":"games/game-6-s3.arc",
                  "size":16_000_000, "sha512":"c"*128}}),
        ])
        publish.write_catalogs(site, catalog, None, b"", sign, v1.PUBLIC_BASE)
        index = json.loads((site / "v1/index.json").read_bytes())
        self.assertEqual((index["format"], index["schema"]), (1, "arclet-store-v1"))
        self.assertNotIn("max_game_package_bytes", index)
        self.assertEqual(set(p.name for p in site.iterdir()), {"v1"})
        data = {row["id"]: row for row in v1.read(site, ROOT, verify)["games"]}
        self.assertEqual(set(data), {f"game-{n}" for n in range(1,7)})
        self.assertEqual(data["game-5"]["size"], (128 << 20) + 1)
        self.assertEqual(data["game-6"]["downloads"]["esp32s3"]["size"], 16_000_000)

    def test_system_and_driver_sizes_are_not_game_policy(self):
        for kind in ("system", "driver"):
            row = game(5, kind=kind, size=16_000_000,
                       **({"driver": DRIVER} if kind == "driver" else {}))
            row["downloads"] = {"esp32s3": {"url":"games/game-5-s3.arc",
                                "size":16_000_001, "sha512":"c"*128}}
            publish.write_catalogs(self.root, dict(self.catalog, games=[row]), None, b"", sign, v1.PUBLIC_BASE)
            result = v1.read(self.root, ROOT, verify)["games"][0]
            self.assertEqual((result["kind"], result["size"], result["downloads"]["esp32s3"]["size"]),
                             (kind, 16_000_000, 16_000_001))

    def test_icon_maintenance_retains_large_binary(self):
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
        publish.write_catalogs(old,catalog,None,b"",sign,v1.PUBLIC_BASE)
        archive=self.root/"pages.tar"
        with tarfile.open(archive,"w") as tar:
            tar.add(old,arcname=".")
        out=self.root/"restored"
        self.assertEqual(publish.restore_legacy_icons(archive,out,ROOT,verify,None,b"",sign,{}),
                         set(legacy_icons.ART))
        modern=v1.read(out,ROOT,verify)
        self.assertFalse((out / "v2").exists())
        self.assertEqual(listing_reviews.package_integrity(modern,out)[path],digest)
        self.assertEqual(next(row["size"] for row in modern["games"] if row["id"]=="modern-only"),16_000_000)

    def test_real_limits(self):
        for row in (game(0, size=MAX_ARC_BYTES+1),
                    game(0, downloads={"esp32s3":{"url":"games/game-0-s3.arc",
                        "size":MAX_ARC_BYTES+1,"sha512":"a"*128}}),
                    game(0, kind="system", size=MAX_ARC_BYTES+1),
                    game(0, kind="driver", driver=DRIVER, size=MAX_ARC_BYTES+1),
                    game(0, size=True)):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "signed package"):
                v1.documents(dict(self.catalog, games=[row]))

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
        with patch.object(reviewed,"MAX_ARC_BYTES",len(raw)):
            with patch.object(reviewed, "sign_file") as signer:
                with self.assertRaisesRegex(ValueError,"final signed package"):
                    reviewed.materialize(record,private,self.root,None,cert)
                signer.assert_not_called()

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

    def test_git_provider_limit_is_explicit_and_never_applied_to_published_catalog(self):
        blob = arc_fixture()
        digest = hashlib.sha512(blob).hexdigest()
        path = self.root / "builds/test-game" / (digest + ".arc")
        path.parent.mkdir(parents=True)
        path.write_bytes(blob)
        with patch.dict(os.environ, ARCLET_STORE_GIT_BLOB_LIMIT_BYTES=str(len(blob) - 1)):
            with self.assertRaisesRegex(ValueError, "provider"):
                with reviewed.package_file(self.root, "test-game", digest):
                    self.fail("over-provider bytes were mapped")
            # This signed record already exists; the ingestion policy cannot
            # hide it or change its size.
            row = game(1, size=(128 << 20) + 1)
            v1.write(self.root, dict(self.catalog, games=[row]), None, b"", sign)
            self.assertEqual(v1.read(self.root, ROOT, verify)["games"][0]["size"], (128 << 20) + 1)
        with patch.dict(os.environ, ARCLET_STORE_GIT_BLOB_LIMIT_BYTES=str(len(blob))):
            with reviewed.package_file(self.root, "test-game", digest) as mapped:
                self.assertEqual(len(mapped), len(blob))

    def test_baseline_never_requests_an_alternate_format(self):
        visited = []
        def fetch(path, _limit):
            visited.append(path)
            raise HTTPError(path,404,"fixture missing",None,None)
        with self.assertRaises(HTTPError):
            baseline.restore_live(self.root/"missing", ROOT, verify, fetch)
        self.assertEqual(visited, ["v1/index.json"])


@unittest.skipUnless(os.environ.get("ARCLET_STORE_TEST_LARGE") == "1", "opt-in file-backed package signing near/above 128 MiB")
class ExactSizePublish(unittest.TestCase):
    def test_reviewed_full_cli_signs_at_size_boundary(self):
        self.publish_fixture(archived=False)

    def test_archived_review_full_cli_uses_oidc_and_signs_at_size_boundary(self):
        self.publish_fixture(archived=True)

    def test_reusable_job_cli_carries_verified_system_driver_and_unrelated_games(self):
        self.publish_fixture(archived=True,reusable=True)

    def publish_fixture(self, *, archived, reusable=False):
        sdk = Path(os.environ["ARCLET_SDK"]).resolve()
        os_tools = sdk / "os/tools"
        tools = os_tools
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
            signed_size = ((128 << 20) + 4) if archived else (100 << 20)
            body_end = signed_size-len(cert)-72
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
                games=["arclet:must-not-touch-system"] if reusable else [],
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
            modern=v1.read(site,root_pub,ed25519.verify)
            self.assertFalse((site / "v2").exists())
            self.assertFalse((site / "catalog.json").exists())
            for path, data in old_packages.items():
                self.assertEqual((site/path).read_bytes(),data)
            for original_row in rows:
                retained = next(row for row in modern["games"] if row["id"]==original_row["id"])
                self.assertEqual(retained["sha512"],original_row["sha512"])
            result=next(row for row in modern["games"] if row["id"]==project)
            self.assertEqual((result["size"],result["build_sha512"],result["review_id"]),
                             (signed_size,source_digest,14))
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
