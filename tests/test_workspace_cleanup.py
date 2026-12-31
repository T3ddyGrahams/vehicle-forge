from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import game_resources
import project
import project_library
import workspace_cleanup
import workspace_paths
import workspace_storage as storage
from test_package_status import fixture
from tools import setup_sources, encoder_release
from vehicle_runtime import library, package_storage


class VerifiedMoves(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root/"VehicleForge"
        self.dest = self.root/"Custom workspace"
        self.home.mkdir()
        self.enterContext(patch.object(library, "HOME", self.home))
        self.enterContext(patch.object(game_resources, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(storage, "cleanup_idle"))

    def seed(self):
        home = self.home
        for rel in ("Compiler/cache/tmp", "GameData/VerifiedInputs", "References/ref", "Projects", "Builds",
                    "Studio/wheels", "Studio/studio-runtime", "cache/qtshadercache-test"):
            (home/rel).mkdir(parents=True)
        for rel in ("Projects/body.glb", "References/ref/catalog.pso", "References/ref/car_hi.zft",
                    "Studio/wheels/example.whl", "Studio/studio-runtime/editor.pyd", "cache/qtshadercache-test/shader"):
            (home/rel).write_bytes(b"fixture")
        catalog = home/"GameData/VerifiedInputs"/("a"*64 + ".psin")
        catalog.write_bytes(b"input")
        game_resources.save("profile", dict(catalog=str(catalog), title="", changeset="", vise=""))
        project.save(game_resources.cache_path(), dict(source=str(home/"References/ref")))
        project.save(home/"Projects/car.vehicle", dict(source=str(home/"Projects/body.glb")))
        return catalog

    def review(self, prior, dest, mappings=None):
        return storage.cleanup_candidates(self.home, prior, dest, mappings)

    def remove(self, plan):
        return storage.remove_verified_copies(self.home, plan.prior, plan.target, plan)

    def test_reported_layout_empty_trees_metadata_and_restart(self):
        self.seed()
        old_index = game_resources.cache_path()
        maps = storage.activate(self.home, self.dest, action="move")
        plan = self.review(self.home, self.dest, maps)
        self.assertIn(old_index, plan.identities)
        self.assertIn(self.home/"GameData/profiles-v1.json", plan.identities)
        self.assertIn("Current workspace", plan.details())
        count, size, skipped = self.remove(plan)
        self.assertFalse(skipped)
        self.assertEqual((count, size), (len(plan), plan.size))
        self.assertGreaterEqual(plan.removed_dirs, 9)
        for _ in range(5):
            self.assertEqual(set(p.name for p in self.home.iterdir()), {"library.lock","Studio","cache","workspace-v1.json"})
            self.assertEqual(workspace_paths.cache_root(self.home), self.dest)
            self.assertEqual(project_library.require(self.home), self.dest/"Projects")
            self.assertEqual(package_storage.builds(self.home, write=True), self.dest/"Builds")
            self.assertTrue(setup_sources.cache().is_relative_to(self.dest))
            self.assertTrue(game_resources.cache_path().is_relative_to(self.dest))
            self.assertEqual(project.load(game_resources.cache_path())["source"], str(self.dest/"References/ref"))
            self.assertEqual(project.load(self.dest/"Projects/car.vehicle")["source"], str(self.dest/"Projects/body.glb"))
        self.assertTrue((self.home/"Studio/studio-runtime/editor.pyd").is_file())
        self.assertFalse((self.home/"Studio/wheels").exists())
        self.assertFalse(self.review(self.home, self.dest))

    def test_repair_after_old_migration_does_not_require_moving_again(self):
        self.seed()
        storage.activate(self.home, self.dest, action="copy")
        (self.home/"References/ref/car_hi.zft").unlink()
        old = self.home/"References/ref/private.txt"
        old.write_text("personal")
        (self.dest/"References/ref/private.txt").write_text("personal")
        plan = self.review(self.home, self.dest)
        self.assertIn(old, plan.retained)
        self.assertIn(self.home/"Compiler/cache/tmp", plan.directories)
        self.assertIn(self.home/"GameData/profiles-v1.json", plan.identities)
        self.remove(plan)
        self.assertFalse((self.home/"Compiler").exists())
        self.assertTrue(old.is_file())
        self.assertEqual(workspace_paths.root(self.home), self.dest)

    def test_previous_custom_workspace_store_and_reset(self):
        (self.home/"Installed").mkdir()
        fixture(self.home/"Installed/example")
        storage.activate(self.home, self.dest, action="copy")
        other = self.root/"Next"
        maps = storage.activate(self.home, other, action="move")
        plan = self.review(self.dest, other, maps)
        self.assertTrue(plan)
        self.remove(plan)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertNotIn(self.dest, workspace_cleanup.previous(self.home))
        self.assertTrue((package_storage.installed(self.home)/"example/package.json").is_file())
        storage.activate(self.home, self.home, action="open")
        self.assertEqual(workspace_paths.root(self.home), self.home)
        self.assertTrue((self.home/"Installed/example/package.json").is_file())

    def test_recheck_links_modified_files_and_changed_target(self):
        self.seed()
        maps = storage.activate(self.home,self.dest,action="move")
        plan = self.review(self.home,self.dest,maps)
        src = self.home/"References/ref/catalog.pso"
        other = self.home/"References/ref/car_hi.zft"
        os.link(other,self.root/"hardlink")
        dst = self.dest/"References/ref/catalog.pso"
        dst.write_text("changed")
        new = self.home/"Compiler/cache/tmp/private"
        new.write_bytes(b"new")
        _, _, skipped = self.remove(plan)
        self.assertIn(src, skipped)
        self.assertIn(other, skipped)
        self.assertTrue(src.exists() and other.exists() and new.exists())
        self.assertIn(new.parent, plan.retained)
        storage.activate(self.home,self.home,action="open")
        with self.assertRaises(ValueError):
            self.remove(plan)

    def test_repair_avoids_reparse_points_and_foreign_paths(self):
        self.seed()
        storage.activate(self.home,self.dest,action="move")
        outside = self.root/"original"
        outside.mkdir()
        (outside/"car_hi.zft").write_bytes(b"fixture")
        path = self.home/"References/ref"
        path.rename(self.home/"saved")
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside),str(path))
        else:
            path.symlink_to(outside, target_is_directory=True)
        plan = self.review(self.home,self.dest)
        self.assertIn(path, plan.retained)
        self.remove(plan)
        self.assertTrue((outside/"car_hi.zft").is_file())
        with self.assertRaises(ValueError):
            self.review(outside,self.dest)

    def test_missing_drive_and_replacement_while_reviewing(self):
        self.seed()
        maps = storage.activate(self.home,self.dest,action="move")
        plan = self.review(self.home,self.dest,maps)
        self.dest.rename(self.root/"unplugged")
        for task in (lambda: self.remove(plan), lambda: workspace_paths.cache_root(self.home),
                     lambda: project_library.require(self.home), lambda: package_storage.builds(self.home, write=True),
                     lambda: game_resources.read(), setup_sources.cache):
            with self.assertRaisesRegex(ValueError, "Reconnect"):
                task()
        self.assertFalse(self.dest.exists())
        self.assertTrue((self.home/"Projects/body.glb").exists())

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
    def test_locked_file_retained(self):
        self.seed()
        maps = storage.activate(self.home,self.dest,action="move")
        file = self.home/"Projects/body.glb"
        plan = self.review(self.home,self.dest,maps)
        with file.open("rb"):
            _, _, skipped = self.remove(plan)
        self.assertIn(file, skipped)
        self.assertTrue(file.is_file())

    def test_import_build_install_then_move_and_reuse(self):
        import build_storage
        folder = self.home/"Projects"/("gta5-" + "c"*32)
        folder.mkdir(parents=True)
        project.save(folder/"import.vehicle", {"source":"vehicle.glb"})
        (folder/"vehicle.glb").write_bytes(b"fixture")
        storage.activate(self.home, self.dest, action="copy")
        self.remove(self.review(self.home, self.dest))
        self.assertFalse(folder.exists())
        source = self.dest/"Projects"/folder.name/"vehicle.glb"
        self.assertEqual(source.read_bytes(), b"fixture")
        self.assertTrue(workspace_paths.inactive_project(self.home, folder/"import.vehicle"))
        self.assertFalse(workspace_paths.inactive_project(self.home, source.parent/"import.vehicle"))
        self.assertFalse(workspace_paths.inactive_project(self.home, self.root/"external.vehicle"))
        model = dict(model="example", config={"wheel_source":"imported"})
        def generate(p, paths, target, scratch):
            fixture(target/"native")
            project.save(target/"config.json", paths)
            (target/"resources").mkdir()
            project.save(target/"resources"/"conversion-report.json", {"summary":"test"})
            (target/"identity-text.preview.bin").write_bytes(b"fixture")
        other = self.root/"Again"
        with patch.object(project, "HOME", self.home), patch.object(build_storage, "inputs", return_value=("1"*64, {}, 0)), \
                patch("native_preflight.check_package"):
            output = build_storage.compile_once(model, {}, generate)
            self.assertTrue(output.is_relative_to(self.dest/"Builds"))
            library.publish("example", output, base=self.home)
            cache = self.dest/"Studio/wheels"
            cache.mkdir(parents=True)
            (cache/"example.whl").write_bytes(b"fixture")
            maps = storage.activate(self.home, other, action="move")
            plan = self.review(self.dest, other, maps)
            self.assertFalse(plan.retained)
            self.assertIn(output.parent/"resources/conversion-report.json", plan.identities)
            self.assertIn(self.dest/"Studio", plan.directories)
            index = package_storage.runtime_data(self.home)
            self.assertEqual(project.load(index/"catalog.json")[0]["model"], "example")
            self.assertIn("example", (index/"addons.tsv").read_text())
            self.remove(plan)
            self.assertEqual(list(self.dest.iterdir()), [])
            again = build_storage.compile_once(model, {}, self.fail)
            self.assertTrue(again.is_relative_to(other/"Builds"))
            library.publish("example", again, base=self.home)
            self.assertTrue(package_storage.installed(self.home).is_relative_to(other))
            self.assertFalse((self.home/"Builds").exists())

    def test_partially_cleaned_custom_library_can_reopen(self):
        (self.home/"Installed").mkdir()
        fixture(self.home/"Installed/example")
        storage.activate(self.home, self.dest, action="copy")
        other = self.root/"Next"
        (self.dest/"Projects/personal.txt").write_text("keep")
        maps = storage.activate(self.home, other, action="move")
        plan = self.review(self.dest, other, maps)
        self.remove(plan)
        storage.activate(self.home, self.dest, action="open")
        self.assertEqual(list(library.discover(self.home)), [])
        self.assertEqual((self.dest/"Projects/personal.txt").read_text(), "keep")
        storage.activate(self.home, other, action="open")
        self.assertEqual([x["modelId"] for x in library.discover(self.home)], ["example"])

    def test_modified_build_retains_prior_reports_and_package(self):
        import build_storage
        folder = self.home/"Builds"/("example-" + "0"*20)
        folder.mkdir(parents=True)
        fixture(folder/"native")
        project.save(folder/"config.json", {})
        project.save(folder/"build-inputs.json", build_storage._receipt(folder, "0"*64))
        maps = storage.activate(self.home, self.dest, action="move")
        plan = self.review(self.home, self.dest, maps)
        project.save(folder/"config.json", {"modified": True})
        self.remove(plan)
        self.assertIn(folder, plan.retained)
        self.assertTrue((folder/"native/package.json").is_file())
        self.assertTrue((folder/"build-inputs.json").is_file())

    def test_receipt_alone_never_identifies_compiler_code(self):
        root = self.home/"Compiler"/encoder_release.SOURCE_ID
        root.mkdir(parents=True)
        file = root/(encoder_release.NAME + ".exe")
        file.write_bytes(b"foreign")
        maps = storage.activate(self.home, self.dest, action="move")
        plan = self.review(self.home, self.dest, maps)
        self.assertIn(file, plan.retained)
        self.remove(plan)
        self.assertTrue(file.is_file())
