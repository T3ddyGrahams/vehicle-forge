from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest

from vehicle_runtime import mod_bundle as bundle, mod_target as target, mod_transaction as tx
from vehicle_runtime.core import save


class TestDeployment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.base = home/"Prüfung mit Leerzeichen"
        self.base.mkdir()
        self.exe = self.base/"game.exe"
        self.exe.write_bytes(b"untouched")
        self.mods = self.base/"mods"
        self.pair = dict(path=str(self.exe), mods=str(self.mods), components={tx.ENTRY: "hash"})
        self.enterContext(patch.object(tx, "HOME", home))
        self.enterContext(patch.object(target, "pairing", return_value=self.pair))
        self.enterContext(patch.object(target, "approved", return_value=True))
        self.idle = self.enterContext(patch.object(tx, "_idle"))
        self.flag = b"first"

    def stage(self, dest):
        (dest / tx.ENTRY).write_bytes(self.flag)
        (dest / tx.FOLDER / "runtime/mods").mkdir(parents=True)
        (dest / tx.FOLDER / "runtime/source").write_bytes(self.flag)
        meta = dict(schema=1, owner=tx.FOLDER, pairing=self.pair, files=bundle.inventory(dest))
        save(dest / tx.MARK, meta)
        return meta

    def install(self, **kw):
        return tx.publish(self.exe, "sample", self.pair, self.stage, **kw)

    def verify(self, flag):
        m, missing, changed = tx.assess(self.mods)
        self.assertTrue(m)
        self.assertEqual((missing, changed), ([], []))
        self.assertEqual((self.mods / tx.ENTRY).read_bytes(), flag)
        self.assertEqual((self.mods / tx.FOLDER / "runtime/source").read_bytes(), flag)
        self.assertEqual(self.exe.read_bytes(), b"untouched")
        self.assertFalse(any(self.mods.glob(".vf-install-*")))

    def test_select_uninstall_reinstall_around_existing_mod(self):
        self.mods.mkdir()
        other = self.mods/"third-party.dll"
        other.write_bytes(b"user mod")
        self.install()
        self.verify(b"first")
        self.flag = b"second"
        self.install()
        self.verify(b"second")
        tx.publish(self.exe, "sample", self.pair, None)
        self.assertEqual(list(self.mods.iterdir()), [other])
        self.install()
        self.assertEqual(other.read_bytes(), b"user mod")
        self.verify(b"second")

    def test_rollback_after_each_swap(self):
        self.install()
        move = tx._move
        for fail in range(1, 5):
            n = 0

            def interrupt(a, b, slot):
                nonlocal n
                move(a, b, slot)
                n += 1
                if n == fail:
                    raise OSError("interrupted")

            with self.subTest(fail=fail), patch.object(tx, "_move", interrupt):
                self.flag = b"replacement"
                self.assertRaises(OSError, self.install)
                self.verify(b"first")

    def test_persistent_recovery_after_interruption(self):
        self.install()
        self.flag = b"replacement"
        move = tx._move
        n = 0

        def interrupt(a, b, slot):
            nonlocal n
            move(a, b, slot)
            n += 1
            if n == 3:
                raise RuntimeError("interrupted")

        with patch.object(tx, "_move", interrupt), patch.object(tx, "recover", return_value=False):
            self.assertRaises(RuntimeError, self.install)
        self.assertRaises(ValueError, tx.assess, self.mods)
        self.assertTrue(tx.recover(self.mods))
        self.verify(b"first")

    def test_rollback_with_missing_entry(self):
        self.install()
        (self.mods / tx.ENTRY).unlink()
        self.flag = b"repair"
        self.assertIn(tx.ENTRY, tx.assess(self.mods)[1])
        self.install()
        self.verify(b"repair")

    def test_modified_entry_explicit_only(self):
        self.install()
        (self.mods / tx.ENTRY).write_bytes(b"foreign")
        self.assertRaises(ValueError, self.install)
        self.assertEqual((self.mods / tx.ENTRY).read_bytes(), b"foreign")
        self.assertRaises(ValueError, tx.publish, self.exe, "sample", self.pair, None)

    def test_changed_candidate_never_replaces_working_generation(self):
        self.install()
        self.flag=b"second"
        def watch():
            pending,=self.mods.glob(".vf-install-*/next")
            (pending / tx.FOLDER / "runtime/source").write_bytes(b"edited")
            return False
        with self.assertRaisesRegex(ValueError, "changed"):
            self.install(cancelled=watch)
        self.assertEqual((self.mods / tx.ENTRY).read_bytes(), b"first")
        self.assertEqual((self.mods / tx.FOLDER / "runtime/source").read_bytes(), b"first")
        keep,=self.mods.glob(".vf-*/next/VehicleForge/runtime/source")
        self.assertEqual(keep.read_bytes(), b"edited")
        self.install()
        self.verify(b"second")
        self.assertEqual(keep.read_bytes(), b"edited")

    def test_untouched_on_cancel_or_running(self):
        self.install()
        self.flag = b"cancelled"
        self.assertRaises(InterruptedError, self.install, cancelled=lambda: True)
        self.verify(b"first")
        self.idle.side_effect = [None, PermissionError("active")]
        self.assertRaises(PermissionError, self.install)
        self.verify(b"first")

    def test_externally_linked_input_rejected(self):
        self.install()
        file = self.mods / tx.FOLDER / "runtime/source"
        try:
            (self.base / "other").hardlink_to(file)
        except OSError:
            self.skipTest("No hard link support")
        self.assertRaises(ValueError, self.install)

    def test_inner_alias_only_for_its_matching_resource(self):
        self.install()
        root = self.mods / tx.FOLDER / "runtime/mods"
        first, second = root / "common/sdk_addons/a.zft", root / "stream/addon/a.zft"
        first.parent.mkdir(parents=True)
        second.parent.mkdir(parents=True)
        first.write_bytes(b"only own files")
        try:
            second.hardlink_to(first)
        except OSError:
            self.skipTest("No hard link support")
        bundle.inventory(self.mods)
        second.rename(second.with_name("b.zft"))
        self.assertRaises(ValueError, bundle.inventory, self.mods)

    def test_missing_target_consent_or_changed_host_aborts(self):
        with patch.object(target, "approved", return_value=False):
            self.assertRaises(PermissionError, self.install)
        self.assertFalse(self.mods.exists())
        with patch.object(target, "pairing", side_effect=[self.pair, {}]):
            self.assertRaises(ValueError, self.install)
        self.assertFalse(any(self.mods.iterdir()))

    def test_ownership_never_granted_by_folder_or_marker_alone(self):
        self.mods.mkdir()
        self.stage(self.mods)
        self.assertRaises(ValueError, self.install)
        self.assertEqual((self.mods / tx.ENTRY).read_bytes(), self.flag)

    def test_unknown_nested_content_survives(self):
        self.install()
        unknown = self.mods / tx.FOLDER / "my-project.zip"
        unknown.write_bytes(b"safe")
        self.assertRaises(ValueError, self.install)
        self.assertRaises(ValueError, tx.publish, self.exe, "sample", self.pair, None)
        self.assertEqual(unknown.read_bytes(), b"safe")

    def test_language_overrides_survive_update_uninstall_reinstall(self):
        self.install()
        lang = self.mods / tx.FOLDER / "runtime/plugins/locales/es-ES.json"
        lang.parent.mkdir(parents=True)
        lang.write_bytes(b'{"Button":"prueba"}')
        self.flag = b"next"
        self.install()
        self.verify(self.flag)
        self.assertNotIn(lang.relative_to(self.mods).as_posix(), tx.assess(self.mods)[0]["files"])
        tx.publish(self.exe, "sample", self.pair, None)
        self.assertFalse((self.mods / tx.ENTRY).exists())
        self.assertFalse((self.mods / tx.MARK).exists())
        self.assertEqual(lang.read_bytes(), b'{"Button":"prueba"}')
        self.install()
        self.verify(self.flag)
        self.assertEqual(lang.read_bytes(), b'{"Button":"prueba"}')

    def test_new_file_during_update_survives(self):
        self.install()
        note = self.mods / tx.FOLDER / "runtime/note.txt"

        def build(dest):
            result = self.stage(dest)
            note.write_bytes(b"added during update")
            return result
        with self.assertRaisesRegex(ValueError, "Unmanaged"):
            tx.publish(self.exe, "sample", self.pair, build)
        self.assertEqual(note.read_bytes(), b"added during update")
        self.assertFalse(any(self.mods.glob(".vf-install-*")))

    def test_locale_interrupt_rollback(self):
        self.install()
        lang = self.mods / tx.FOLDER / "runtime/plugins/locales/test.json"
        lang.parent.mkdir(parents=True)
        lang.write_bytes(b"{}")
        move = tx._move

        def interrupt(a, b, slot):
            move(a, b, slot)
            if a.name == "next" and slot == tx.FOLDER:
                raise RuntimeError("interrupted")
        with patch.object(tx, "_move", interrupt):
            self.assertRaises(RuntimeError, tx.publish, self.exe, "sample", self.pair, None)
        self.verify(self.flag)
        self.assertEqual(lang.read_bytes(), b"{}")

    def _pause_after_folder(self, *, repair=False):
        move=tx._move
        def stop(src,dest,slot):
            move(src,dest,slot)
            if src.name=="next" and slot==tx.FOLDER:
                raise RuntimeError("interrupted activation")
        with patch.object(tx,"_move",stop), patch.object(tx,"recover",return_value=False):
            self.assertRaises(RuntimeError,self.install,confirmed_repair=repair)

    def test_interrupted_activation_never_discards_later_changes(self):
        self.install()
        self.flag=b"next"
        self._pause_after_folder()
        root=self.mods/tx.FOLDER/"runtime"
        for path in (root/"note",root/"source",root/"plugins/locales/user.json"):
            with self.subTest(path=path):
                path.parent.mkdir(parents=True,exist_ok=True)
                previous = path.read_bytes() if path.exists() else None
                path.write_bytes(b"edited")
                with self.assertRaises(ValueError):
                    tx.recover(self.mods)
                self.assertEqual(path.read_bytes(),b"edited")
                self.assertTrue(tx._paths(self.mods)[1].exists())
                if previous is None:
                    path.unlink()
                else:
                    path.write_bytes(previous)
        self.assertTrue(tx.recover(self.mods))
        self.verify(b"first")

    def test_failed_repair_preserves_changed_translation(self):
        self.install()
        (self.mods/tx.ENTRY).write_bytes(b"broken")
        language=self.mods/tx._LANG/"fr.json"
        language.parent.mkdir(parents=True)
        language.write_bytes(b"{}")
        self.flag=b"replacement"
        self._pause_after_folder(repair=True)
        language.write_bytes(b'{"new":true}')
        self.assertRaises(ValueError,tx.recover,self.mods)
        self.assertEqual(language.read_bytes(),b'{"new":true}')
        language.write_bytes(b"{}")
        self.assertTrue(tx.recover(self.mods))
        self.assertEqual((self.mods/tx.ENTRY).read_bytes(),b"broken")
        self.assertEqual(language.read_bytes(),b"{}")

    def test_translation_remainder_must_be_a_directory(self):
        self.install()
        locale=self.mods/tx._LANG
        locale.mkdir(parents=True)
        (locale/"fr.json").write_bytes(b"{}")
        tx.publish(self.exe,"sample",self.pair,None)
        destination=self.mods/tx.FOLDER
        destination.rename(self.mods/"user-backup")
        destination.write_bytes(b"user-data")
        self.assertRaises(ValueError,self.install)
        self.assertEqual(destination.read_bytes(),b"user-data")

    def test_damaged_same_size_change_during_repair_kept(self):
        self.install()
        source=self.mods/tx.FOLDER/"runtime/source"
        source.write_bytes(b"bad")
        def concurrent(dest):
            source.write_bytes(b"new")
            return self.stage(dest)
        self.assertRaises(ValueError,tx.publish,self.exe,"sample",self.pair,concurrent,confirmed_repair=True)
        self.assertEqual(source.read_bytes(),b"new")
        self.assertFalse(any(self.mods.glob(".vf-install-*")))

    def test_late_edit_not_retired_after_commit(self):
        self.install()
        move=tx._move
        old=self.mods/tx.FOLDER/"runtime/source"
        def adjust(src,dst,key):
            if src==self.mods and key==tx.ENTRY:
                old.write_bytes(b"late change")
            move(src,dst,key)
        self.flag=b"replacement"
        with patch.object(tx,"_move",adjust):
            self.assertRaises(ValueError,self.install)
        previous,=self.mods.glob(".vf-install-*/previous")
        self.assertEqual((previous/tx.FOLDER/"runtime/source").read_bytes(),b"late change")
        self.assertTrue(tx._paths(self.mods)[1].is_file())

    def test_commit_notification_follows_durable_marker_even_if_save_raises(self):
        self.install()
        current, journal = tx._paths(self.mods)
        for identical in (True, False):
            self.flag = b"first" if identical else b"second"
            for persisted in (False, True):
                commits = []

                def fail_save(path, value):
                    marker = path == journal and value["phase"] == "installed" if identical else path == current
                    if marker:
                        if persisted:
                            save(path, value)
                        raise OSError("commit interrupted")
                    save(path, value)

                with self.subTest(identical=identical, persisted=persisted), patch.object(tx, "save", fail_save):
                    with self.assertRaisesRegex(OSError, "commit interrupted"):
                        self.install(on_commit=lambda: commits.append(True))
                    self.assertEqual(commits, [True] if persisted else [])
                    self.verify(self.flag if persisted else b"first")

    def test_postcommit_additional_translation_can_finish(self):
        self.install()
        base=self.mods/tx._LANG
        base.mkdir(parents=True)
        (base/"existing.json").write_bytes(b"{}")
        self.flag=b"second"
        def stop(path,value):
            if path.suffix==".pending" and value["phase"]=="done":
                raise OSError("interrupted journal")
            save(path,value)
        with patch.object(tx,"save",stop),patch.object(tx,"recover",return_value=False):
            self.assertRaises(OSError,self.install)
        (base/"new.json").write_bytes(b"later")
        self.assertTrue(tx.recover(self.mods))
        self.verify(b"second")
        self.assertEqual((base/"new.json").read_bytes(),b"later")
        self.assertEqual((base/"existing.json").read_bytes(),b"{}")

    def test_journal_failure_retains_only_unverified_inputs(self):
        self.install()
        with patch.object(tx,"save",side_effect=OSError("quota")):
            self.assertRaises(OSError,self.install)
        self.verify(b"first")
        def partial(dest):
            (dest/"unverified.txt").write_bytes(b"not in manifest")
            raise OSError("quota")
        with self.assertWarns(RuntimeWarning):
            self.assertRaises(OSError,tx.publish,self.exe,"sample",self.pair,partial)
        self.verify(b"first")
        saved,=self.mods.glob(".vf-recovery-*/next/unverified.txt")
        self.assertEqual(saved.read_bytes(),b"not in manifest")
        self.install()
        self.assertEqual(saved.read_bytes(),b"not in manifest")

    def test_generated_diagnostics_are_independent(self):
        self.install()
        folder = self.mods / tx.FOLDER / "runtime"
        (folder / "vise.log").write_text("runtime log")
        (folder / "plugins/locales").mkdir(parents=True)
        (folder / "plugins/locales/en.json").write_text("{}")
        self.assertFalse(tx.assess(self.mods)[1])
