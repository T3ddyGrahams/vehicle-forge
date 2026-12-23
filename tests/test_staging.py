"""Exercise startup replacement on tiny, independent files. No native host is run."""
import hashlib
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import project
from vehicle_runtime import library, reference_host, runners


class StartupStaging(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("vehicle_runtime.platform_support.IS_WINDOWS", True))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for module in (library, reference_host, runners):
            self.enterContext(patch.object(module, "HOME", self.home))
        root = self.home / "session"
        self.provider = root / runners.PROVIDER
        self.provider.mkdir(parents=True)
        (self.provider / "old").write_bytes(b"keep")
        self.other = self.provider.with_name(".vehicles-other")
        self.other.mkdir()
        (self.other / "marker").write_bytes(b"unrelated")

        self.previous = zlib.compress(b"old")
        self.new = zlib.compress(b"new")
        self.assertEqual(len(self.new), len(self.previous))
        self.original = self.home / "original" / "packs.rpf"
        self.private = self.home / "private" / "packs.rpf"
        for path, body in ((self.original, zlib.compress(b"src")), (self.private, self.previous)):
            path.parent.mkdir()
            path.write_bytes(b"head" + body + b"tail")
        self.source = self.original.read_bytes()
        self.before = self.private.read_bytes()

        exe = root / "bin" / "fixture.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"synthetic host")
        title = self.private.with_name("title.exe")
        title.write_bytes(b"synthetic title")
        self.profile = self.home / "multi-host.json"
        project.save(self.profile, dict(root=str(root), provider=runners.PROVIDER, process=exe.name,
                                        privateArchive=str(self.private), arguments=["run", str(title)],
                                        environment=dict(VISE_NOTIFY_ONLY="1"),
                                        lastBody=hashlib.sha256(b"old").hexdigest()))
        self.profile_before = self.profile.read_bytes()
        self.existing_backup = self.home / "restore-existing"
        self.existing_backup.mkdir()
        (self.existing_backup / "marker").write_bytes(b"previous backup")
        self.enterContext(patch.dict(runners.HOSTS, {project.digest(exe): ("fixture", 1)}))
        self.enterContext(patch.multiple(runners, TITLE=project.digest(title), COMPONENTS={}))
        self.enterContext(patch.multiple(reference_host, ENTRY=4, STORED=len(self.previous)))
        self.enterContext(patch.object(reference_host, "environment", return_value={"archive": self.original}))
        self.idle = self.enterContext(patch.object(reference_host, "idle"))
        self.compile = self.enterContext(patch.object(reference_host, "compile_set", side_effect=self.build))

    def build(self, work, base):
        (work / "sdk_addons").mkdir()
        (work / "sdk_addons" / "new").write_bytes(b"staged")
        (work / "startup.deflate").write_bytes(self.new)
        return hashlib.sha256(b"new").hexdigest()

    def assert_clean(self):
        self.assertEqual(self.original.read_bytes(), self.source)
        self.assertEqual((self.existing_backup / "marker").read_bytes(), b"previous backup")
        self.assertEqual(set(self.provider.parent.glob(".vehicles-*")), {self.other})
        self.assertEqual((self.other / "marker").read_bytes(), b"unrelated")

    def assert_restored(self):
        self.assertEqual(self.private.read_bytes(), self.before)
        self.assertEqual(self.profile.read_bytes(), self.profile_before)
        self.assertEqual(list(self.provider.iterdir()), [self.provider / "old"])
        self.assertEqual((self.provider / "old").read_bytes(), b"keep")
        self.assert_clean()

    def test_success_retains_backup(self):
        backup = reference_host.stage()
        self.assertEqual((backup / "previous.deflate").read_bytes(), self.previous)
        self.assertEqual((backup / "provider" / "old").read_bytes(), b"keep")
        self.assertEqual((backup / "profile.json").read_bytes(), self.profile_before)
        self.assertEqual((self.provider / "sdk_addons" / "new").read_bytes(), b"staged")
        self.assertEqual(self.private.read_bytes(), b"head" + self.new + b"tail")
        self.assertEqual(project.load(self.profile)["lastBody"], hashlib.sha256(b"new").hexdigest())
        self.assert_clean()

    def test_compile_failure_discards_partial_output(self):
        def fail(work, base):
            self.build(work, base)
            raise ValueError("resource allocation exhausted")

        self.compile.side_effect = fail
        with self.assertRaisesRegex(ValueError, "resource allocation exhausted"):
            reference_host.stage()
        self.assert_restored()

    def test_host_became_busy(self):
        self.idle.side_effect = [None, ValueError("busy")]
        with self.assertRaisesRegex(ValueError, "busy"):
            reference_host.stage()
        self.assert_restored()

    def test_provider_rename_failure(self):
        rename = Path.rename

        def fail(path, target):
            if path.name.startswith(".vehicles-") and target == self.provider:
                raise PermissionError("provider")
            return rename(path, target)

        with patch.object(Path, "rename", fail), self.assertRaisesRegex(PermissionError, "provider"):
            reference_host.stage()
        self.assert_restored()

    def test_interrupt_after_provider_moves(self):
        rename = Path.rename
        for phase, same_volume in (("old", True), ("new", True), ("old", False), ("new", False)):
            with self.subTest(phase=phase, same_volume=same_volume):
                def interrupt(path, target):
                    result = rename(path, target)
                    if (phase == "old" and path == self.provider and (target.name == "provider" or target.name.startswith(".previous-"))
                            or phase == "new" and path.name.startswith(".vehicles-") and target == self.provider):
                        raise KeyboardInterrupt()
                    return result

                with (patch.object(Path, "rename", interrupt),
                      patch.object(reference_host, "same_volume", return_value=same_volume),
                      self.assertRaises(KeyboardInterrupt)):
                    reference_host.stage()
                self.assert_restored()
        self.test_success_retains_backup()

    def test_interrupt_after_profile_replace(self):
        # Preserve even noncanonical JSON formatting byte-for-byte.
        self.profile.write_bytes(self.profile_before + b"\n ")
        self.profile_before = self.profile.read_bytes()
        replace = Path.replace

        def interrupt(path, target):
            result = replace(path, target)
            if path == self.profile.with_suffix(".json.tmp") and target == self.profile:
                raise KeyboardInterrupt()
            return result

        with patch.object(Path, "replace", interrupt), self.assertRaises(KeyboardInterrupt):
            reference_host.stage()
        self.assert_restored()
        self.test_success_retains_backup()

    def test_archive_flush_failure(self):
        writes = []

        def fail(fd):
            writes.append(self.private.read_bytes())
            raise OSError("flush")

        with patch.object(reference_host.os, "fsync", fail), self.assertRaisesRegex(OSError, "flush"):
            reference_host.stage()
        self.assert_restored()
        self.assertEqual(writes[0], b"head" + self.new + b"tail")

    def test_wrong_size_cannot_overwrite_the_next_entry(self):
        def oversized(work, base):
            checksum = self.build(work, base)
            (work / "startup.deflate").write_bytes(self.new + b"!")
            return checksum

        self.compile.side_effect = oversized
        with self.assertRaisesRegex(ValueError, "size"):
            reference_host.stage()
        self.assert_restored()

    def fail_profile(self, error):
        def fail(path, data):
            if path == self.profile:
                self.assertTrue((self.provider / "sdk_addons" / "new").exists())
                raise error
            project.save(path, data)

        self.enterContext(patch.object(reference_host, "save", fail))

    def test_profile_save_failure(self):
        self.fail_profile(OSError("profile"))
        with self.assertRaisesRegex(OSError, "profile"):
            reference_host.stage()
        self.assert_restored()

    def test_interrupted_first_install_removes_new_provider(self):
        (self.provider / "old").unlink()
        self.provider.rmdir()
        self.fail_profile(KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            reference_host.stage()
        self.assertFalse(self.provider.exists())
        self.assertEqual(self.private.read_bytes(), self.before)
        self.assertEqual(self.profile.read_bytes(), self.profile_before)
        self.assert_clean()

    def test_hard_link_rejected_before_compilation(self):
        (self.home / "link").hardlink_to(self.private)
        with self.assertRaisesRegex(ValueError, "separate writable test copy"):
            reference_host.stage()
        self.compile.assert_not_called()
        self.assert_restored()

    def test_archive_bound_to_another_profile(self):
        other = runners.directory("a" * 24)
        other.mkdir(parents=True)
        project.save(other / "runner.json", {})
        project.save(other / "multi-host.json", dict(privateArchive=str(self.private)))
        with self.assertRaisesRegex(ValueError, "separate private"):
            reference_host.stage()
        self.compile.assert_not_called()
        self.assert_restored()
