import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import game_resources
import project
import project_library
import workspace_paths as paths
import workspace_storage as storage
from test_package_status import fixture
from vehicle_runtime import library, package_storage as packages


class WorkspaceStorage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base/"VehicleForge"
        self.dest = self.base/"Destination"
        self.profile = self.home/"Runners"/("a"*24)/"VehicleForge"
        for path in (self.home/"Projects", self.home/"Installed", self.home/"Builds",
                     self.profile/"Installed", self.dest):
            path.mkdir(parents=True)
        self.enterContext(patch.object(library,"HOME",self.home))
        self.enterContext(patch.object(game_resources,"home",return_value=self.home))
        self.row = fixture(self.profile/"Installed/example")

    def test_editor_downloads_follow_workspace_without_loading_code_from_it(self):
        import hashlib
        from tools import bootstrap
        installed = self.home / "Studio"
        old = installed / "wheels"
        old.mkdir(parents=True)
        archive = old / "demo-1-py3-none-any.whl"
        archive.write_bytes(b"fixture")
        (old / "incomplete.tmp").write_bytes(b"partial")
        (installed / "python.exe").write_bytes(b"unrelated")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        with patch.object(bootstrap, "CACHE", installed), patch.object(bootstrap, "urlopen") as network:
            storage.activate(self.home, self.dest, action="move")
            migrated = self.dest / "Studio/wheels" / archive.name
            self.assertEqual(list((self.dest / "Studio/wheels").iterdir()), [migrated])
            self.assertFalse((self.dest / "Studio/python.exe").exists())
            self.assertEqual(bootstrap.wheel("demo", "1", digest, offline=True), migrated)
            migrated.unlink()
            self.assertEqual(bootstrap.wheel("demo", "1", digest, offline=True), migrated)
            self.dest.rename(self.base / "disconnected")
            with self.assertRaisesRegex(ValueError, "Reconnect"):
                bootstrap.wheel("demo", "1", digest)
            self.assertEqual(archive.read_bytes(), b"fixture")
            network.assert_not_called()

    def test_new_runtime_index_uses_selected_workspace(self):
        storage.activate(self.home,self.dest,action="create")
        library.refresh(self.profile)
        output=packages.runtime_data(self.profile)
        self.assertEqual(output,self.dest/"RunnerSessions"/("a"*24)/"VehicleForge")
        self.assertTrue((output/"addons.tsv").is_file())
        self.assertTrue((output/"catalog.json").is_file())
        self.assertFalse((self.profile/"addons.tsv").exists())

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", False)
    def test_offline_cleanup_requires_an_unbound_workspace(self):
        original = self.home/"Projects/car.glb"
        original.write_bytes(b"fixture model")
        mappings = storage.activate(self.home, self.dest, action="move")
        candidates = storage.cleanup_candidates(self.home, self.home, self.dest, mappings)
        self.assertIn(original, [row[0] for row in candidates])
        for path in (self.home/"multi-host.json", self.profile/"multi-host.json"):
            project.save(path, {"process": "synthetic.exe"})
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Windows"):
                storage.remove_verified_copies(self.home, self.home, self.dest, candidates)
            self.assertTrue(original.is_file())
            path.unlink()
        storage.remove_verified_copies(self.home, self.home, self.dest, candidates)
        self.assertFalse(original.exists())

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_cleanup_checks_windows_processes_before_copy_removal(self):
        project.save(self.profile/"multi-host.json", {"process": "synthetic.exe"})
        with patch("vehicle_runtime.reference_host.idle") as idle:
            storage.cleanup_idle(self.home)
        self.assertEqual({call.args[0]["process"] for call in idle.call_args_list},
                         {"vodka.exe", "larp.exe", "darner.exe", "game_scarlett_master.exe", "synthetic.exe"})

    def test_cleanup_removes_only_identical_copies_after_activation(self):
        original=self.home/"Projects/car.glb"
        original.write_bytes(b"fixture model")
        changed=self.home/"Projects/changed.glb"
        changed.write_bytes(b"keep")
        unrelated=self.home/"unrelated.txt"
        unrelated.write_bytes(b"keep")
        maps=storage.activate(self.home,self.dest,action="move")
        with patch.object(storage,"cleanup_idle"):
            candidates=storage.cleanup_candidates(self.home,self.home,self.dest,maps)
            self.assertIn(original,[row[0] for row in candidates])
            changed.write_bytes(b"new edit")
            removed,reclaimed,skipped=storage.remove_verified_copies(self.home,self.home,self.dest,candidates)
        self.assertGreaterEqual(removed,1)
        self.assertGreaterEqual(reclaimed,len(b"fixture model"))
        self.assertIn(changed,skipped)
        self.assertFalse(original.exists())
        self.assertTrue(unrelated.is_file())
        self.assertEqual((self.dest/"Projects/car.glb").read_bytes(),b"fixture model")
        self.assertEqual(changed.read_bytes(),b"new edit")

    def test_cleanup_retains_original_game_data_inside_moved_root(self):
        source=self.home/"GameData"/"original"
        source.mkdir(parents=True)
        archive=source/"packs.rpf"
        archive.write_bytes(b"original fixture")
        game_resources.write_json(self.home/"GameData"/"profiles-v1.json",{
            "schema":1,"active":"game", "profiles":{"game":{
                "build":game_resources.BUILD,"directory":str(source),"title":"",
                "catalog":"","changeset":"","vise":""}}})
        maps=storage.activate(self.home,self.dest,action="move")
        self.assertFalse((self.dest/"GameData"/"original"/"packs.rpf").exists())
        with patch.object(storage,"cleanup_idle"):
            candidates=storage.cleanup_candidates(self.home,self.home,self.dest,maps)
            self.assertNotIn(archive,[row[0] for row in candidates])
            storage.remove_verified_copies(self.home,self.home,self.dest,candidates)
        self.assertEqual(archive.read_bytes(),b"original fixture")

    def test_legacy_sources_profiles_recovery_and_cache(self):
        projects = self.base/"old projects"
        packages_dir = self.base/"old output"
        projects.mkdir()
        packages_dir.mkdir()
        project_library.configure(self.home,projects)
        packages.configure(self.home,packages_dir,projects,migrate=True)
        (packages_dir/"job").mkdir()
        fixture(packages_dir/"job/native")
        (packages_dir/"personal").write_bytes(b"private")
        old = projects/"import.vehicle"
        project.save(old,{"source":str(projects/"car.glb")})
        project.save(projects/"relative.vehicle",{"source":"car.glb"})
        (projects/"car.glb").write_bytes(b"model")
        (projects/"texture.png").write_bytes(b"fixture")
        (self.home/"Recovery").mkdir()
        project.save(self.home/"Recovery/backup.vehicle",project.load(old))
        thumb = project_library.thumbnail_name
        (self.home/"Thumbnails").mkdir()
        (self.home/"Thumbnails"/thumb(old)).write_bytes(b"image")
        catalog = self.home/"GameData/VerifiedInputs/input.psin"
        catalog.parent.mkdir(parents=True)
        catalog.write_bytes(b"test")
        game_resources.save("profile",dict(catalog=str(catalog),title=str(self.base/"external.exe")))
        project.save(game_resources.cache_path(),dict(source=str(self.home/"References/ref")))
        (self.home/"References/ref").mkdir(parents=True)
        previous = packages.storage_id(self.profile)
        storage.activate(self.home,self.dest,migrate=True)
        new = self.dest/"Projects"
        self.assertEqual(project_library.require(self.home),new)
        self.assertEqual(project.load(new/old.name)["source"],str(new/"car.glb"))
        self.assertEqual(project.load(new/"relative.vehicle")["source"],"car.glb")
        self.assertEqual(project.load(self.dest/"Recovery/backup.vehicle")["source"],str(new/"car.glb"))
        self.assertEqual((new/"texture.png").read_bytes(),b"fixture")
        self.assertEqual((self.dest/"Thumbnails"/thumb(new/old.name)).read_bytes(),b"image")
        self.assertEqual(list(library.discover(self.profile)),[self.row])
        self.assertNotEqual(packages.storage_id(self.profile),previous)
        self.assertEqual(library.check_build(self.dest/"Builds/job/native"),self.row)
        self.assertFalse((self.dest/"Builds/personal").exists())
        self.assertEqual(project.load(game_resources.cache_path())["source"],str(self.dest/"References/ref"))
        self.assertEqual(game_resources.read()["profiles"]["profile"]["title"],str(self.base/"external.exe"))
        storage.activate(self.home,self.home)
        self.assertEqual(project_library.location(self.home),projects)
        self.assertEqual(packages.location(self.home),packages_dir)
        self.assertEqual(project.load(old)["source"],str(projects/"car.glb"))

    def test_decline_cancel_disconnect_and_reset(self):
        self.assertEqual(paths.root(self.home),self.home)
        self.assertIsNone(storage.activate(self.home,self.dest,migrate=True,confirm=lambda n,f:False))
        self.assertEqual(list(self.dest.iterdir()),[])
        storage.activate(self.home,self.dest)
        self.assertEqual(list(library.discover(self.profile)),[])
        self.dest.rename(self.base/"offline")
        with self.assertRaisesRegex(ValueError,"Reconnect"):
            project_library.require(self.home)
        with self.assertRaises(ValueError):
            packages.builds(self.home,write=True)
        with self.assertRaises(ValueError):
            game_resources.save("new",{})
        self.assertFalse(self.dest.exists())
        storage.activate(self.home,self.home)
        self.assertEqual(list(library.discover(self.profile)),[self.row])

    def test_failure_retains_source(self):
        for fault in (patch.object(storage,"atomic_json",side_effect=KeyboardInterrupt),
                      patch.object(storage,"copy_verified",side_effect=OSError),
                      patch.object(storage.shutil,"disk_usage",return_value=SimpleNamespace(free=1)),
                      patch.object(storage.tempfile,"NamedTemporaryFile",side_effect=PermissionError)):
            with fault, self.assertRaises((OSError,ValueError,KeyboardInterrupt)):
                storage.activate(self.home,self.dest,migrate=True)
            self.assertEqual(paths.location(self.home),self.home)
            self.assertEqual(list(library.discover(self.profile)),[self.row])
            self.assertEqual(list(self.dest.iterdir()),[])

    def test_nested_move_manual_relocation_and_reopen(self):
        src = self.home/"Projects/car.glb"
        src.write_bytes(b"fixture")
        project.save(src.with_suffix(".vehicle"),dict(source=str(src)))
        target = self.dest/"車 1"/"nested"
        storage.activate(self.home,target,action="move")
        relocated = self.base/"moved"
        target.rename(relocated)
        storage.activate(self.home,relocated,action="open")
        self.assertEqual(paths.root(self.home),relocated)
        self.assertEqual(list(library.discover(self.profile)),[self.row])
        file = relocated/"Projects/car.vehicle"
        self.assertEqual(project.load(file)["source"],str(file.with_suffix(".glb")))
        self.assertEqual(project.load(next(file.parent.glob("*.before-move-*")))["source"],
                         str(target/"Projects/car.glb"))
        storage.activate(self.home,self.home)
        storage.activate(self.home,relocated,action="open")
        self.assertEqual(paths.root(self.home),relocated)

    def test_unmarked_legacy_and_restored_settings(self):
        import shutil
        for name in ("Projects","Builds","Installed","Runners"):
            shutil.copytree(self.home/name,self.dest/name)
        storage.activate(self.home,self.dest,action="open")
        self.assertEqual(packages.installed(self.profile),self.dest/"Runners"/self.profile.parent.name/"VehicleForge/Installed")
        self.assertEqual(list(library.discover(self.profile)),[self.row])
        storage.activate(self.home,self.home)
        storage.activate(self.home,self.dest)
        self.assertEqual(list(library.discover(self.profile)),[self.row])

    def test_reject_partial_or_unrelated_destination(self):
        (self.dest/"personal").write_bytes(b"keep")
        for action in ("create","move","open"):
            with self.assertRaises(ValueError):
                storage.activate(self.home,self.dest,action=action)
        (self.dest/".vf-copy-interrupted").mkdir()
        with self.assertRaisesRegex(ValueError,"Incomplete migration"):
            storage.activate(self.home,self.dest)
        self.assertEqual((self.dest/"personal").read_bytes(),b"keep")
        self.assertEqual(paths.root(self.home),self.home)

    def test_metadata_rollback_on_settings_write_failure(self):
        target = self.base/"target"
        src = self.home/"Projects/car.vehicle"
        project.save(src,dict(source=str(src.with_suffix(".glb"))))
        storage.activate(self.home,self.dest,action="move")
        self.dest.rename(target)
        f = target/"Projects/car.vehicle"
        original = f.read_bytes()
        write = storage.atomic_json
        def fail(path,data):
            if path.name==paths.SETTINGS:
                raise PermissionError()
            write(path,data)
        with patch.object(storage,"atomic_json",side_effect=fail), self.assertRaises(PermissionError):
            storage.activate(self.home,target,action="open")
        self.assertEqual(f.read_bytes(),original)
        self.assertEqual(paths.location(self.home),self.dest)

    @patch("vehicle_runtime.platform_support.IS_WINDOWS", True)
    def test_cross_volume_vfs_rollback(self):
        import hashlib
        import zlib
        from vehicle_runtime import reference_host as host
        storage.activate(self.home,self.dest)
        old = zlib.compress(b"old")
        new = zlib.compress(b"new")
        archive = self.base/"synthetic.bin"
        archive.write_bytes(old)
        provider = self.base/"data/vise_addons"
        provider.mkdir(parents=True)
        (provider/"original").write_bytes(b"keep")
        profile = self.home/"multi-host.json"
        project.save(profile,dict(root=str(self.base),provider="data/vise_addons",
                                  privateArchive=str(archive),lastBody=hashlib.sha256(b"old").hexdigest()))
        def compile_set(out, base):
            (out/"startup.deflate").write_bytes(new)
            return hashlib.sha256(b"new").hexdigest()
        self.enterContext(patch.multiple(host, HOME=self.home, ENTRY=0, STORED=len(old),
                                        idle=lambda cfg:None, compile_set=compile_set,
                                        same_volume=lambda *_:False, environment=lambda _:{"archive":"fixture"}))
        self.enterContext(patch.object(host.runners,"require",return_value=self.home))
        self.enterContext(patch.object(host.runners,"isolated_archive",return_value=archive))
        def fail_commit(path, data):
            if path == profile:
                raise OSError("write failed")
            project.save(path,data)
        with patch.object(host,"save",side_effect=fail_commit), self.assertRaisesRegex(OSError,"write failed"):
            host.stage()
        self.assertEqual(archive.read_bytes(),old)
        self.assertEqual((provider/"original").read_bytes(),b"keep")
        backup = host.stage()
        self.assertTrue(backup.is_relative_to(self.dest))
        self.assertEqual((backup/"provider/original").read_bytes(),b"keep")
        self.assertEqual(archive.read_bytes(),new)
        self.assertEqual((provider/"startup.deflate").read_bytes(),new)

    def test_storage_review_reads_native_binding_without_guessing_an_archive(self):
        game = self.base/"Original"
        project.save(self.profile/"multi-host.json", dict(nativeMod=True, sharedGameSource=str(game)))
        locations = storage.review_locations(self.home, self.home)
        self.assertIn(("game", self.profile.parent.name[:8], game), locations)
        self.assertIn(("native", self.profile.parent.name[:8], None), locations)
        self.assertFalse(any(row.kind == "private" for row in locations))
        self.assertFalse(game.exists())

    def test_storage_review_follows_profile_store_settings_without_creating_folders(self):
        key = self.profile.parent.name
        external = self.base/"Offline drive"
        generation = ".vf-installed-" + "7"*32
        project.save(self.home/"project-library.json", dict(directory=str(external/"Projects")))
        store = external/generation/key
        project.save(self.home/"package-storage.json",
                     dict(schema=1, directory=str(external/"Builds"), generation=generation, stores={key:str(store)}))
        project.save(self.profile/"runner.json", dict(label="Direct", nativeMod=True,
                     executable=str(external/"Runner"/"run.exe"), mods=str(external/"Runner"/"mods")))
        project.save(self.profile/"multi-host.json", dict(nativeMod=True, sharedGameSource=str(external/"Game")))
        locations = storage.review_locations(self.home, self.home)
        self.assertIn(("projects", "", external/"Projects"), locations)
        self.assertIn(("builds", "", external/"Builds"), locations)
        self.assertIn(("store", key[:8], store), locations)
        self.assertIn(("native", "Direct", external/"Runner"/"mods"), locations)
        self.assertFalse(external.exists())

    def test_conflicts_and_corruption(self):
        (self.profile/"Installed/example/example.zft").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError,"Invalid resource"):
            storage.activate(self.home,self.dest,migrate=True)
        (self.dest/"keep").write_text("unchanged")
        with self.assertRaises(ValueError):
            storage.activate(self.home,self.dest)
        with self.assertRaises(ValueError):
            storage.activate(self.home,self.home/"Projects")
        self.assertEqual((self.dest/"keep").read_text(),"unchanged")
