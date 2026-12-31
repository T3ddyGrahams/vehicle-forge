"""Storage regressions use only disposable files and the normal validation paths."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zlib

import build_storage
import game_resources
import project
import storage_review
import workspace_storage
from test_package_status import fixture
from vehicle_runtime import library, package_storage, package_status, source_player, studio_history


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root/"VehicleForge"
        self.home.mkdir()
        self.enterContext(patch.object(project, "HOME", self.home))
        self.enterContext(patch.object(library, "HOME", self.home))
        self.enterContext(patch.object(game_resources, "home", return_value=self.home))

    def test_build_reuses_verified_output_and_repairs_without_overwriting_damage(self):
        def generate(p, paths, target, scratch):
            scratch.mkdir()
            (scratch/"raw.zft").write_bytes(b"temporary")
            fixture(target/"native")
        p = dict(model="example", config={"wheel_source":"imported"})
        with patch.object(build_storage, "inputs", return_value=("1"*64, {}, 0)), \
             patch("native_preflight.check_package") as check:
            first = build_storage.compile_once(p, {}, generate)
            self.assertEqual(list(first.parent.parent.iterdir()), [first.parent])
            again = build_storage.compile_once(p, {}, self.fail)
            self.assertEqual(again, first)
            check.assert_called_once_with(first, "example", wheel_source="imported")
            (first/"example.zft").write_bytes(b"corrupt")
            second = build_storage.compile_once(p, {}, generate)
            self.assertNotEqual(first, second)
            self.assertEqual((first/"example.zft").read_bytes(), b"corrupt")
            self.assertEqual(second, build_storage.compile_once(p, {}, self.fail))

    def test_build_key_covers_source_textures_options_donor_archive_and_compiler(self):
        inputs = self.root/"data"
        inputs.mkdir()
        paths = {name: inputs/name for name in ("source","texture","archive","encoder","index","donor")}
        for path in paths.values():
            path.write_bytes(b"one")
        project.save(paths["index"], {"source":"path", "records":[1]})
        compiler = self.root/"compiler"
        compiler.mkdir()
        paths["code"] = compiler/"make.py"
        paths["code"].write_bytes(b"one")
        with patch.object(project, "ROOT", self.root), \
             patch.object(project, "assets", return_value=[paths["source"], paths["texture"]]), \
             patch("tools.setup_sources.encoder_path", return_value=paths["encoder"]), \
             patch("reference_data.settings", return_value=paths["index"]):
            def key(wheels="imported"):
                return build_storage.inputs(dict(source=str(paths["source"]), wheels=wheels),
                        dict(archive=paths["archive"], catalog=paths["donor"]))[0]
            before = key()
            self.assertNotEqual(before, key("donor"))
            for name in ("source", "texture", "archive", "encoder", "donor", "code"):
                with self.subTest(name=name):
                    paths[name].write_bytes(b"two")
                    self.assertNotEqual(before, key())
                    paths[name].write_bytes(b"one")
            self.assertEqual(before, key())

    def test_compile_error_and_enospc_leave_no_staging(self):
        def fail(p, paths, target, scratch):
            (target/"partial").write_bytes(b"partial")
            raise RuntimeError("interrupted")
        p = dict(model="example", config={})
        with patch.object(build_storage, "inputs", return_value=("2"*64, {}, 0)):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                build_storage.compile_once(p, {}, fail)
            with patch("shutil.disk_usage") as space:
                space.return_value.free = 1024
                with self.assertRaisesRegex(ValueError, "available"):
                    build_storage.compile_once(p, {}, fail)
        self.assertFalse(list((self.home/"Builds").iterdir()))

    def test_successful_jobs_keep_one_log_but_not_partial_jobs(self):
        for text in ("first", "second"):
            job = Path(tempfile.mkdtemp(dir=self.home))
            project.save(job/"job.json", dict(action="compile"))
            (job/"build.log").write_text(text)
            current = build_storage.keep_latest_log(job, "compile")
            self.assertEqual(current.read_text(), text)
            self.assertFalse(job.exists())
        self.assertEqual(len(list(self.home.glob("*.log"))), 1)
        current.write_text("changed")
        job = Path(tempfile.mkdtemp(dir=self.home))
        project.save(job/"job.json", dict(action="compile"))
        (job/"build.log").write_text("extra")
        self.assertEqual(build_storage.keep_latest_log(job, "compile"), job/"build.log")
        self.assertEqual(current.read_text(), "changed")

    def test_migration_with_checked_history_and_workspace_downloads(self):
        for sub in ("Projects", "Builds", "Installed", "RunnerSources", "RunnerBuilds"):
            (self.home/sub).mkdir()
        (self.home/"RunnerSources/source.zip").write_bytes(b"pin")
        (self.home/"RunnerBuilds/manifest").write_bytes(b"component")
        row = fixture(self.home/"Installed/example")
        old = package_status.revision(row)
        studio_history.backup(self.home, "example", old)
        dest = self.root/"moved"
        workspace_storage.activate(self.home, dest, action="move")
        new = package_storage.installed(self.home)
        self.assertEqual(library.check_build(new/".history"/old), row)
        self.assertEqual((dest/"RunnerBuilds/manifest").read_bytes(), b"component")
        with patch.object(source_player, "home", return_value=self.home):
            self.assertEqual(source_player.inputs(), dest/"RunnerSources")
            self.assertEqual((source_player.inputs()/"source.zip").read_bytes(), b"pin")
            self.assertEqual(source_player.pointer("lmb-0.8.1").parent, self.home/"LocalRunnerBuilds")

    def test_identical_install_refreshes_the_catalog_without_copying(self):
        source = self.root/"native"
        fixture(source)
        with patch("native_preflight.check_package"):
            library.publish("example", source, base=self.home)
            index = self.home/"catalog.json"
            index.unlink()
            with patch("shutil.copyfile", side_effect=AssertionError):
                library.publish("example", source, base=self.home)
            self.assertEqual(project.load(index)[0]["model"], "example")

    def test_cache_review_preserves_shared_unknown_changed_and_session_files(self):
        folder = self.home/"Compression"
        folder.mkdir()
        payload = b"fixture"
        packed = zlib.compress(payload)
        path = folder/(hashlib.sha256(payload).hexdigest()+".deflate")
        other = folder/("b"*64+".deflate")
        path.write_bytes(packed)
        other.write_bytes(packed)
        session = self.home/"RunnerSessions"/"profile"/"cache"
        session.mkdir(parents=True)
        (session/path.name).write_bytes(packed)
        with patch("metadata_control.STORED", len(packed)):
            root, sizes, candidates = storage_review.inventory(self.home)
            self.assertEqual(sizes["removable"], len(packed))
            self.assertEqual(set(candidates), {path.name})
            path.write_bytes(b"changed")
            self.assertEqual(storage_review.clear(self.home, root, candidates), 0)
            path.write_bytes(packed)
            _, _, candidates = storage_review.inventory(self.home)
            link = self.root/"link"
            os.link(path, link)
            self.assertEqual(storage_review.clear(self.home, root, candidates), 0)
            link.unlink()
            _, _, candidates = storage_review.inventory(self.home)
            self.assertEqual(storage_review.clear(self.home, root, candidates), len(packed))
        self.assertFalse(path.exists())
        self.assertTrue(other.exists())
        self.assertTrue((session/path.name).is_file())

    def test_matching_archive_copies_are_counted_but_kept_private(self):
        for key in ("first", "second"):
            folder = self.home/"GameEnvironments"/key
            folder.mkdir(parents=True)
            (folder/"packs.rpf").write_bytes(b"same")
        _, sizes, candidates = storage_review.inventory(self.home, compare=True)
        self.assertEqual((sizes["runners"], sizes["duplicates"], candidates), (8, 1, {}))

    def test_native_mod_and_private_archive_skip_originals_inside_the_workspace(self):
        game = self.home/"GameData"/"Original"
        runner = self.home/"Original runner"
        native = self.home/"Runners"/("a"*24)/"VehicleForge"
        fallback = self.home/"Runners"/("b"*24)/"VehicleForge"
        private = self.home/"Separate copy"/"packs.rpf"
        for folder in (game, runner/"mods", native, fallback, private.parent):
            folder.mkdir(parents=True)
        (game/"packs.rpf").write_bytes(b"untouched game")
        (runner/"mods"/"other.mod").write_bytes(b"untouched mod")
        private.write_bytes(b"copy")
        project.save(native/"runner.json", dict(label="Native", executable=str(runner/"run.exe")))
        project.save(native/"multi-host.json", dict(nativeMod=True, sharedGameSource=str(game),
                                                    mods=str(runner/"mods")))
        project.save(fallback/"multi-host.json", dict(process="Fallback", sharedGameSource=str(game),
                                                      privateArchive=str(private)))
        os.link(game/"packs.rpf", self.home/"shared-one")
        os.link(game/"packs.rpf", self.home/"shared-two")
        before = Path.iterdir
        def guarded(folder):
            self.assertFalse(any(folder.is_relative_to(path) for path in (game, runner)))
            return before(folder)
        details = []
        with patch.object(Path, "iterdir", guarded):
            _, sizes, preview = storage_review.inventory(self.home, True, details=details)
        self.assertEqual(preview, {})
        self.assertEqual((sizes["native"], sizes["private"], sizes["archives"]), (1, 1, 1))
        self.assertEqual(sizes["archive_bytes"], 4)
        self.assertEqual(sizes["shared"], len(b"untouched game"))
        metadata = sum(p.stat().st_size for folder in (native, fallback) for p in folder.iterdir())
        self.assertEqual(sizes["total"], metadata + 4)
        self.assertTrue(any("Native mod" in line and "no private packs.rpf" in line and
                            str(runner/"mods") in line and "excluded" in line for line in details))
        self.assertTrue(any("private archive" in line and "4 bytes" in line for line in details))

    def test_linked_or_unavailable_private_archive_is_not_a_measured_copy(self):
        game = self.home/"GameData"/"Original"
        game.mkdir(parents=True)
        (game/"packs.rpf").write_bytes(b"original")
        alias = self.home/"GameEnvironments"/"view"/"packs.rpf"
        alias.parent.mkdir(parents=True)
        os.link(game/"packs.rpf", alias)
        project.save(self.home/"multi-host.json", dict(privateArchive=str(alias), sharedGameSource=str(game)))
        for expected in ("Shared file", "Not measured"):
            details = []
            _, sizes, preview = storage_review.inventory(self.home, True, details=details)
            self.assertEqual((sizes["archives"], sizes["archive_bytes"], sizes["duplicates"]), (0, 0, 0))
            self.assertEqual(preview, {})
            self.assertTrue(any(expected in line and str(alias) in line for line in details))
            alias.unlink(missing_ok=True)

    def test_authorized_original_directory_is_not_a_cache_cleanup_source(self):
        folder = self.home/"Compression"
        folder.mkdir()
        payload = b"fixture"
        packed = zlib.compress(payload)
        path = folder/(hashlib.sha256(payload).hexdigest()+".deflate")
        path.write_bytes(packed)
        game_resources.save("Source", dict(directory=str(folder)))
        with patch("metadata_control.STORED", len(packed)), patch.object(storage_review, "_cache_file") as check:
            _, sizes, preview = storage_review.inventory(self.home)
            check.assert_not_called()
        self.assertEqual((sizes["removable"], preview), (0, {}))
        self.assertEqual(path.read_bytes(), packed)

    def test_external_mod_and_moved_workspace_are_separate_and_no_paths_are_probed(self):
        dest = self.root/"Moved"
        dest.mkdir()
        workspace_storage.activate(self.home, dest, action="create")
        original = self.root/"Detached"
        key = "a"*24
        native = self.home/"Runners"/key/"VehicleForge"
        native.mkdir(parents=True)
        session = dest/"RunnerSessions"/key/"session"
        session.mkdir(parents=True)
        (session/"log").write_bytes(b"event")
        copy = dest/"GameData"/"VerifiedInputs"/"sample.psin"
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"copied")
        project.save(native/"multi-host.json", dict(nativeMod=True, sharedGameSource=str(original/"Game"),
                                                   root=str(session), mods=str(original/"mods")))
        project.save(self.home/"multi-host.json", dict(privateArchive=str(original/"private"/"packs.rpf")))
        game_resources.save("Workspace", dict(catalog=str(copy), changeset=str(original/"other.xml")))
        before = Path.stat
        def guarded(path, *args, **kwargs):
            self.assertFalse(path.is_relative_to(original))
            return before(path, *args, **kwargs)
        details = []
        with patch.object(Path, "stat", guarded):
            workspace, sizes, preview = storage_review.inventory(self.home, True, details=details)
        self.assertEqual(workspace, dest)
        self.assertEqual((sizes["native_external"], sizes["private_external"], sizes["archives"]), (1, 1, 0))
        self.assertEqual(sizes["runners"], 5)
        self.assertEqual(sizes["resources"], 6 + (dest/"GameData/profiles-v1.json").stat().st_size)
        self.assertEqual(preview, {})
        for path in (original/"mods", original/"other.xml", original/"private"/"packs.rpf"):
            self.assertTrue(any("Outside workspace" in line and str(path) in line for line in details))
        self.assertTrue(any("6 bytes" in line and str(copy) in line for line in details))
        self.assertTrue(any("Workspace folder" in line and str(session) in line for line in details))

    def test_usage_table_does_not_add_profile_counts_or_cache_twice(self):
        for name in ("Installed", "Projects", "Compression", "GameEnvironments/session"):
            (self.home/name).mkdir(parents=True)
        (self.home/"Installed/car").write_bytes(b"car")
        (self.home/"Projects/source").write_bytes(b"model")
        packed = zlib.compress(b"cache")
        cache = self.home/"Compression"/(hashlib.sha256(b"cache").hexdigest()+".deflate")
        cache.write_bytes(packed)
        private = self.home/"GameEnvironments/session/packs.rpf"
        private.write_bytes(b"copy")
        project.save(self.home/"multi-host.json", dict(privateArchive=str(private)))
        direct = self.home/"Runners"/("a"*24)/"VehicleForge"
        direct.mkdir(parents=True)
        outside = self.root/"External mods"
        project.save(direct/"multi-host.json", dict(nativeMod=True, mods=str(outside)))
        records = []
        with patch("metadata_control.STORED", len(packed)):
            _, sizes, _ = storage_review.inventory(self.home, details=records, structured=True)
        self.assertEqual(sizes["removable"], len(packed))
        rows = list(storage_review._usage_rows(sizes))
        self.assertEqual(sum(amount for _,_,amount in rows), sizes["total"])
        self.assertEqual(sum(amount for _,key,amount in rows if key=="installed"), 3)
        self.assertEqual(sum(amount for _,key,amount in rows if key=="runners"), sizes["runners"])
        self.assertFalse(any("packs.rpf" in label or str(self.home) in label for label,_,_ in rows))
        locations = {path:(state, detail) for _,_,state,path,detail in records}
        self.assertIn("Outside workspace", locations[str(outside)][0])
        self.assertIn("no private packs.rpf", locations[str(outside)][1])
        self.assertIn("4 bytes", locations[str(private)][0])
        self.assertIn("private archive", locations[str(private)][1])
        self.assertEqual(dict(storage_review._runner_rows(sizes, False))["Mods outside workspace"], "1")

    def test_external_title_alone_does_not_claim_its_parent_drive(self):
        title = self.root/"game.exe"
        title.write_bytes(b"fixture")
        game_resources.save("Files", dict(title=str(title)))
        details = []
        _, sizes, preview = storage_review.inventory(self.home, details=details)
        self.assertEqual(preview, {})
        self.assertEqual(sizes["total"], (self.home/"GameData/profiles-v1.json").stat().st_size)
        self.assertTrue(any("Outside workspace" in line and str(title) in line for line in details))
        game_resources.save("Files", dict(directory=str(self.root), title=str(title)))
        with self.assertRaisesRegex(ValueError, "overlaps an original"):
            storage_review.inventory(self.home)
