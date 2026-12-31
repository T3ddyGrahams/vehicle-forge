"""Never talks to GitHub or changes the live installation. Test signatures use a disposable key."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

from vehicle_runtime import app_release as r, app_update as update, maintenance as maintenance
from tools import package_studio as maker


def release(tag, draft=False):
    name = r.filename(tag)
    assets = [dict(name=name+suffix, browser_download_url=maker.download(tag)+suffix, size=size, state="uploaded")
              for suffix, size in (("", 999), (".manifest.json", 1200), (".manifest.json.sig", 384))]
    return dict(tag_name=tag, prerelease="-" in tag, published_at="2026-01-01", body="notes", draft=draft, assets=assets)


class Versions(unittest.TestCase):
    def test_channels_and_drafts(self):
        tags = "v0.1.0-alpha.1 v0.1.0-alpha.2 v0.1.0-alpha.10 v0.1.0-beta.1 v0.1.0-rc.1 v0.1.0 v0.2.0".split()
        self.assertEqual(sorted(reversed(tags), key=r.version), tags)
        self.assertEqual(r.version(tags[-1]+"+42"), r.version(tags[-1]))
        self.assertEqual(r.default_channel("v1.0.0"), "Stable")
        self.assertEqual(r.default_channel(tags[0]), "Preview")
        wrong = release("v8.0.0")
        wrong["assets"][0]["browser_download_url"] = "https://example.invalid"
        rows = [release(t) for t in tags]+[wrong, release("v9.0.0", True), release("v7.0.0-alpha.1")]
        self.assertEqual(r.selected(rows, "Stable")["tag"], tags[-1])
        self.assertEqual(r.selected(rows, "Preview")["tag"], "v7.0.0-alpha.1")
        self.assertIsNone(r.selected([wrong, release("v9.0.0", True)], "Preview"))
        for bad in ("v1.2", "v1.02.0", "v1.2.3-01", "v1.0.0?token", "../../tag"):
            self.assertRaises(ValueError, r.version, bad)

    def test_pagination_rate_limit_and_cache(self):
        batch = [release("v0.1.0")]*100
        self.assertEqual(r.discover("Stable", lambda url, _: json.dumps(batch if url.endswith("1") else
                         [release("v1.0.0")]).encode())["tag"], "v1.0.0")
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, LOCALAPPDATA=d):
            with patch.object(r, "discover", side_effect=OSError("offline")) as spy:
                self.assertRaises(OSError, r.check, "Preview", True)
                self.assertIsNone(r.check("Preview", True))
                spy.assert_called_once()
            with patch.object(r, "discover", return_value={"tag":"v0.1.0"}) as spy:
                self.assertEqual(r.check("Stable"), r.check("Stable", True))
                spy.assert_called_once()
            from urllib.error import HTTPError
            with patch("urllib.request.build_opener") as client:
                client.return_value.open.side_effect=HTTPError(r.API,403,"",{},None)
                with self.assertRaisesRegex(ValueError, "limit"):
                    r.discover("Preview")

    def test_no_downgrade(self):
        self.assertRaises(ValueError, update.install, dict(tag="v0.0.1"), r.ROOT.parent, print)
        self.assertRaises(ValueError, update.install, dict(tag=r.VERSION), r.ROOT.parent, print)

    def test_archive_paths_and_links(self):
        for names in (["../x"], ["a/.. /n"], ["/evil"], ["C:/x"], ["a\\x"], ["foo:bar"],
                      ["aux.png"], ["a", "A"], ["a/b."], ["dir/.git/index"]):
            self.assertRaises(ValueError, r.validate_names, names)
        with tempfile.TemporaryDirectory() as d:
            base=Path(d).resolve()
            for index, flags in enumerate((0o120777 << 16, 0x400)):
                archive=base/f"{index}.zip"
                info=zipfile.ZipInfo("name")
                info.external_attr=flags
                with zipfile.ZipFile(archive, "x") as z:
                    z.writestr(info,"elsewhere")
                self.assertRaises(ValueError, r.unpack, archive, base/"next", r.VERSION)
            self.assertFalse((base/"next").exists())
            with patch.dict(os.environ, LOCALAPPDATA=d), update.exclusive():
                with self.assertRaises((ValueError, OSError)), update.exclusive():
                    self.fail("concurrent update")

    def test_docs(self):
        text=(r.ROOT/"README.md").read_text(encoding="utf8")

        def check_badge(body, tag):
            lines = body.splitlines()
            start = lines.index("<!-- alpha-link -->")
            self.assertTrue(lines[start+1].startswith("[![Download Latest Alpha]("))
            self.assertTrue(lines[start+1].endswith(")]("+maker.download(tag)+")"))
            self.assertEqual(lines[start+2], "<!-- /alpha-link -->")

        check_badge(text, r.VERSION)
        for word in ("Download Latest Alpha", "Installation Guide", "Supported Runners", "Report a Bug",
                     "Discord", "Changelog"):
            self.assertIn(word, text[:2200])
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"README.md"
            legacy = text.replace("<!-- alpha-link -->\n", "<!-- alpha-link -->").replace(
                "\n<!-- /alpha-link -->", "<!-- /alpha-link -->")
            path.write_text(legacy, encoding="utf8")
            maker.refresh_readme(path, "v0.1.0-alpha.10")
            check_badge(path.read_text(encoding="utf8"), "v0.1.0-alpha.10")
            maker.refresh_readme(path, r.VERSION)
            self.assertEqual(path.read_text(encoding="utf8"), text)


@unittest.skipUnless(os.name == "nt", "Windows installer and CryptoAPI")
class LocalPackages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        src = base/"pack"
        key = base/"test.dpapi"
        cls.key = key
        public = base/"public"
        ps = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-File", str(r.ROOT/"tools/sign_distribution.ps1"),
                        "-KeyPath",str(key),"-File",str(public),"-Initialize"], check=True)
        cls.enterClassContext(patch.object(r, "PUBLIC", public.read_text("ascii")))
        for name in r.REQUIRED:
            r.write(src/name, (r.ROOT/name).read_bytes())
        fake = b"fixture"
        r.write(src/"Offline/Vise-Forge-1.0.0-windows-x64.zip",fake)
        cls.output = base/"assets"
        cls.info = maker.package(src, cls.output, key, "a"*40, {"version":"1.0.0",
                                  "sha256":hashlib.sha256(fake).hexdigest()}, kind="release")
        cls.info["tag"]=r.VERSION
        cls.archive = cls.output/cls.info["package"]

    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.base/"preferences")))
        self.old=self.base/"Existing installation"
        r.write(self.old/"custom/project.vehicle", b"save")
        r.write(self.old/"settings.ini", b"prefs")
        r.write(self.old/"VehicleForge.exe", b"old")
        r.write(self.base/"outside.glb", b"source")

    def tearDown(self):
        self.assertEqual((self.old/"VehicleForge.exe").read_bytes(), b"old")
        self.assertEqual((self.old/"custom/project.vehicle").read_bytes(), b"save")
        self.assertEqual((self.old/"settings.ini").read_bytes(), b"prefs")
        self.assertEqual((self.base/"outside.glb").read_bytes(), b"source")

    def read(self, url, limit):
        return (self.output/url.rsplit("/",1)[1]).read_bytes()

    def transfer(self,url,limit,sink,notify):
        sink(self.archive.read_bytes())
        notify(limit)

    def install(self, **kw):
        opts=dict(read=self.read,download=self.transfer,wait=lambda *args: None,
                  root=self.old,current="v0.0.9-alpha.2")
        opts.update(kw)
        return update.install(self.info, self.base, lambda *args:None, **opts)

    def test_legacy_migration_activation_and_removal_reinstall(self):
        r.write(self.old/".git/HEAD", b"branch")
        target=self.install()
        self.assertEqual(update.route(self.old,"v0.0.9-alpha.2"),target)
        self.assertEqual((self.old/".git/HEAD").read_bytes(),b"branch")
        self.assertFalse(maintenance.preview(self.base, "", {"application"}, self.old).application)
        inside=target/"user/preferences.ini"
        r.write(inside,b"personal")
        (target/"studio/main.py").write_text("modified")
        (target/"Start Vehicle Forge.cmd").unlink()
        plan=maintenance.preview(self.base,"",{"application"},target)
        self.assertTrue(plan.application)
        maintenance.execute(plan,lambda *_:None)
        self.assertFalse((target/"VehicleForge.exe").exists())
        self.assertEqual(inside.read_bytes(),b"personal")
        self.assertEqual((target/"studio/main.py").read_text(),"modified")
        self.assertTrue((self.install()/"VehicleForge.exe").is_file())

    def test_locked_file_keeps_receipt_for_retry(self):
        target = self.install()
        protected = target/"personal/paint.png"
        r.write(protected, b"private")
        def remove():
            plan = maintenance.preview(self.base, "", {"application"}, target)
            self.assertTrue(plan.application)
            maintenance.execute(plan, lambda *_: None)
        with (target/"studio/main.py").open("rb"), self.assertRaises(PermissionError):
            remove()
        self.assertTrue((target/r.INDEX).is_file())
        self.assertTrue((target/(r.INDEX+".sig")).is_file())
        remove()
        self.assertEqual(protected.read_bytes(), b"private")
        self.assertFalse((target/"studio/main.py").exists())
        self.assertFalse((target/r.INDEX).exists())

    def test_signed_transitions_and_modified_destination(self):
        root, current = self.old, r.VERSION
        for seq, tag in enumerate(("v0.1.0-alpha.10", "v0.1.0-beta.1", "v0.1.0")):
            src = self.base/f"stage{seq}"
            for name in r.REQUIRED:
                r.write(src/name, (r.ROOT/name).read_bytes())
            r.write(src/"Offline/Vise-Forge-1.0.0-windows-x64.zip", b"fixture")
            self.output = self.base/f"assets{seq}"
            meta = maker.package(src, self.output, self.key,
                                 "a"*40, {"version":"1.0.0", "sha256":hashlib.sha256(b"fixture").hexdigest()},
                                 tag=tag, kind="release")
            self.info = dict(meta, tag=tag)
            self.archive = self.output/meta["package"]
            root = self.install(root=root, current=current)
            current = tag
        self.assertEqual(update.route(self.old), root)
        with (root/"VehicleForge.exe").open("ab") as f:
            f.write(b"changed")
        self.assertRaises(ValueError, update.route, self.old)

    def test_repair_exact_version(self):
        target=self.install(current=r.VERSION,repair=True)
        self.assertEqual(r.inspect(target)["version"],r.VERSION)

    def test_invalid_signature_corrupt_package_truncation_and_interruption(self):
        def bad(url,n):
            return bytes(384) if url.endswith(".sig") else self.read(url,n)
        def stop(url,n,sink,_):
            sink(b"incomplete")
            raise InterruptedError()
        self.assertRaises(ValueError,self.install,read=bad)
        self.assertRaises(InterruptedError,self.install,download=stop)
        self.assertRaises(ValueError,self.install,download=lambda u,n,s,t:s(b"x"*n))
        self.assertRaises(ValueError,self.install,download=lambda u,n,s,t:s(b"x"))
        self.assertFalse(update.control(self.old).exists())
        self.assertFalse(list(self.base.glob(".vf-stage-*")))

    def test_permission_and_disk(self):
        with patch("shutil.disk_usage", return_value=type("Disk",(),{"free":0})):
            self.assertRaises(ValueError,self.install)
        with patch.object(Path,"rename",side_effect=PermissionError()):
            self.assertRaises(PermissionError,self.install)
        self.assertFalse(list(self.base.glob(".vf-stage-*")))

    def test_failed_start_or_crash_before_commit(self):
        def fail(*args):
            raise TimeoutError("no healthy window")
        self.assertRaises(TimeoutError,self.install,wait=fail)
        with patch.object(update, "atomic", side_effect=[None,PermissionError()]):
            self.assertRaises(PermissionError,self.install)
        self.assertFalse(update.control(self.old).exists())

    def test_interrupted_activation_recovery(self):
        nonce="2"*32
        path=update.destination(self.base,r.VERSION,nonce)
        r.unpack(self.archive,path,r.VERSION)
        r.write(path/"mine.vehicle",b"x")
        pending=update.state()/"pending.json"
        r.atomic(pending,dict(nonce=nonce,tag=r.VERSION,parent=str(self.base),origin=str(self.old)))
        update.clean_pending(pending)
        self.assertFalse((path/"VehicleForge.exe").exists())
        self.assertEqual((path/"mine.vehicle").read_bytes(),b"x")


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.base)))
        self.source=self.base/"original"
        self.path=self.base/"packs.rpf"
        self.source.write_bytes(b"abc"+b"0"*20+b"tail")
        self.body=b"body"
        self.path.write_bytes(b"abc"+zlib.compress(self.body).ljust(20,b"0")+b"tail")

    def test_private_archive(self):
        args=self.path,self.source,hashlib.sha256(self.body).hexdigest(),3,20
        self.assertEqual(maintenance.verify_archive(*args)[0], self.path)
        self.path.write_bytes(self.path.read_bytes()[:-1]+b"b")
        self.assertRaises(ValueError,maintenance.verify_archive,*args)
        self.assertEqual(self.source.read_bytes(),b"abc"+b"0"*20+b"tail")

    def test_unchanged_owned_shortcuts_only(self):
        link=self.base/"My play.lnk"
        link.write_bytes(b"custom")
        maintenance.record_link(self.base,link)
        link.write_bytes(b"changed")
        other=self.base/"Created.lnk"
        other.write_bytes(b"owned")
        maintenance.record_link(self.base,other)
        plan=maintenance.preview(self.base,"",{"shortcuts"})
        maintenance.execute(plan,lambda *_:None)
        self.assertFalse(other.exists())
        self.assertEqual(link.read_bytes(),b"changed")

    def test_managed_player_and_private_archive_are_scoped(self):
        from tests import test_layered_player as helpers
        from vehicle_runtime import runners, managed_player, game_environment, startup
        helpers.LayeredPlayer.setUp(self)
        self.original = helpers.LayeredPlayer.original.__get__(self)
        old = self.original("vodka-0.9.0", "-original")
        new = self.original("vodka-0.9.0", "-new")
        managed_player.prepare(*old, **self.options)
        managed_player.prepare(*new, **self.options, layered=True)
        other = runners.executable(old[0])
        original = new[1].read_bytes()
        untouched = other.read_bytes()
        key = new[0]
        base = runners.directory(key)
        game = self.root/"Game"
        game.mkdir()
        original_pack = game/"packs.rpf"
        original_pack.write_bytes(self.source.read_bytes())
        workspace = game_environment.destination_for(runners.HOME,key,game)
        archive = workspace/"packs.rpf"
        r.write(archive, self.path.read_bytes())
        cfg = dict(sharedGameSource=str(game), privateArchive=str(archive),
                   lastBody=hashlib.sha256(self.body).hexdigest())
        r.atomic(base/"multi-host.json", cfg)
        self.enterContext(patch.multiple(startup, ENTRY=3, STORED=20))
        with patch.object(runners, "archive_in_use", return_value=True):
            self.assertRaises(ValueError, maintenance.preview, runners.HOME,key,{"integration"})
        plan = maintenance.preview(runners.HOME,key,{"integration"})
        self.assertTrue(plan.components)
        # The Windows process probe is imported into game_environment. Use
        # the same synthetic runner state on every host, including Linux.
        managed_name = runners.executable(key).name
        with patch.object(game_environment, "idle", side_effect=ValueError("running")):
            with self.assertRaisesRegex(ValueError, "running"):
                maintenance.execute(plan,lambda *_:None)
        self.assertTrue(archive.exists())
        self.assertTrue(all(f.exists() for f in plan.components))
        with patch.object(game_environment, "idle") as idle:
            maintenance.execute(plan,lambda *_:None)
            idle.assert_any_call({"process": managed_name})
        self.assertFalse(archive.exists())
        self.assertEqual(original_pack.read_bytes(), self.source.read_bytes())
        self.assertEqual(new[1].read_bytes(), original)
        self.assertEqual(other.read_bytes(), untouched)
        self.assertFalse(any(f.exists() for f in plan.components))
        self.assertEqual(runners.executable(key), new[1])

    def test_native_integration_removal_and_reinstall(self):
        from tests import test_mod_service as example
        fixture=example.NativeModService()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.plan()
        fixture.ready()
        user=fixture.mods/"other.dll"
        user.write_bytes(b"untouched")
        host=fixture.host.read_bytes()
        plan=maintenance.preview(fixture.home, fixture.key, {"integration"})
        self.assertEqual(plan.integration,"Native mods")
        maintenance.execute(plan,lambda *_:None)
        self.assertFalse(fixture.entry.exists())
        self.assertEqual(user.read_bytes(),b"untouched")
        self.assertEqual(fixture.host.read_bytes(),host)
        fixture.ready()
        self.assertEqual(user.read_bytes(),b"untouched")
