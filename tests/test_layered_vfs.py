"""Synthetic VISE 0.9.10 provider snapshots. No original documents or executables."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vehicle_runtime import layered_startup as startup, stock_vfs as vfs
from vehicle_runtime.core import digest, load, save


def write_provider(provider, models, private):
    keys = vfs.stream_keys(models, private)
    data = {"sdk_addons/" + name: name.encode() for name in keys}
    data["resources.tsv"] = "".join(f"{n}\t{h}\n" for n, h in keys.items()).encode()
    data["vehicles.lang"] = b""
    data["startup.deflate"] = b"private"
    if private:
        data[vfs.HANDLING] = b"catalogue"
    handling = {model: {} for model in private}
    data[startup.PATCH] = startup.instructions(models, handling)
    for name, payload in data.items():
        dest = provider / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
    files = {name: digest(provider / name) for name in data}
    index = dict(layeredVfs=True, stagedFiles=files, body="verified", models=models, handling=handling,
                      handlingDigest=files.get(vfs.HANDLING), revisions=dict.fromkeys(models, "0" * 64))
    save(provider / "index.json", index)
    return index


class LayeredVFS(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.layer = self.root / "mods"
        self.receipt = self.root / "forge-layer.json"
        self.cache = self.layer / ".vise_cache"
        self.publish(["example", "second"], ["second"])

    def publish(self, models, private):
        self.provider = self.root / ("provider-" + str(len(models)))
        self.index = write_provider(self.provider, models, private)

    def _consume(self, *, fallback=False):
        root = self.root / (".vf-install-" + "0"*32) / "next"
        dest = root / "VehicleForge/runtime/mods"
        dest.parent.mkdir(parents=True)
        self.provider.rename(root / ".compiled")
        src = root / ".compiled"
        from contextlib import nullcontext
        unavailable = patch.object(Path, "hardlink_to", side_effect=OSError("exFAT")) if fallback else nullcontext()
        with unavailable:
            vfs.stage_layer(src, dest, body="verified", revisions=self.index["revisions"],
                            private_aliases=True, consume_scratch=True)
        self.assertTrue((src/"startup.deflate").is_file())
        self.assertFalse(any((src/"sdk_addons").iterdir()))
        for name in ("example.zft", "second_hi.zft", "second_handlinginfo.zmt"):
            file, alias = dest/"stream/addon"/name, dest/"common/sdk_addons"/name
            self.assertEqual(file.read_bytes(), name.encode())
            self.assertEqual(file.read_bytes(), alias.read_bytes())
            if fallback:
                self.assertFalse(file.samefile(alias))

    def test_move_disposable_generation_without_copying_original(self):
        self._consume()

    def test_move_scratch_on_filesystem_without_links(self):
        self._consume(fallback=True)

    def test_dispose_only_exact_remaining_generated_files(self):
        self._consume()
        src = self.root / (".vf-install-" + "0"*32) / "next/.compiled"
        dst = src.parent / "VehicleForge/runtime/mods"
        expected = digest(src / "index.json")
        extra = src / "private.txt"
        extra.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "changed"):
            vfs.finish_scratch(src, dst, self.index, expected)
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertTrue((src / "resources.tsv").is_file())
        extra.unlink()
        (src / "startup.deflate").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            vfs.finish_scratch(src, dst, self.index, expected)
        self.assertTrue((src / "index.json").is_file())
        self.assertEqual((src / "startup.deflate").read_bytes(), b"changed")
        (src / "startup.deflate").write_bytes(b"private")
        vfs.finish_scratch(src, dst, self.index, expected)
        self.assertFalse(src.exists())
        self.assertTrue((dst / "stream/addon/example.zft").is_file())

    def test_cannot_consume_existing_provider(self):
        with self.assertRaisesRegex(ValueError, "disposable"):
            vfs.stage_layer(self.provider, self.layer, body="verified", revisions=self.index["revisions"],
                            private_aliases=True, consume_scratch=True)
        self.assertFalse(self.layer.exists())
        for name, checksum in self.index["stagedFiles"].items():
            self.assertEqual(digest(self.provider/name), checksum)

    def prepare(self):
        return vfs.prepare_launch(self.root, self.provider, self.index)

    def generated(self):
        self.cache.mkdir()
        return self.cache / vfs._cache_leaf((self.layer / startup.PATCH).read_bytes())

    def test_utf8_path_limit_checks_stream_and_cache_before_publication(self):
        base = self.root / "Ü"
        room = 250 - len(str(base / "x").encode("utf-8")) + 1
        vfs._validate_paths(base, ["x" * room], False)
        with self.assertRaisesRegex(ValueError, "shorter workspace"):
            vfs._validate_paths(base, ["x" * (room + 1)], False)
        long = base / ("x" * (room - 16))
        vfs._validate_paths(long, ["ok"], False)
        with self.assertRaisesRegex(ValueError, "shorter workspace"):
            vfs._validate_paths(long, ["ok"], True)

    def test_patch_replaces_only_the_declaration(self):
        self.assertTrue(self.prepare())
        files = load(self.receipt)
        self.assertEqual(len(files), 2 * 9 + 3)
        self.assertNotIn("common/" + vfs.CHANGESET, files)
        self.assertEqual((self.layer / startup.PATCH).read_bytes(), startup.instructions(["example", "second"], ["second"]))
        for name in vfs.stream_keys(["example", "second"], ["second"]):
            self.assertEqual((self.layer / "stream/addon" / name).read_bytes(), name.encode())
            self.assertEqual((self.layer / "common/sdk_addons" / name).read_bytes(), name.encode())
        self.assertEqual((self.layer / "common/sdk_addons/vehiclehandling").read_bytes(), b"catalogue")
        self.assertEqual((self.layer / "common" / vfs.HANDLING).read_bytes(), b"catalogue")
        self.assertFalse(self.prepare())

    def test_canonical_patch_required_even_when_digest_updated(self):
        path = self.provider / startup.PATCH
        path.write_bytes(path.read_bytes() + b" ")
        self.index["stagedFiles"][startup.PATCH] = digest(path)
        save(self.provider / "index.json", self.index)
        with self.assertRaisesRegex(ValueError, "instructions"):
            self.prepare()
        with self.assertRaisesRegex(ValueError, "instructions"):
            vfs.stage_layer(self.provider, self.layer, body="verified", revisions=self.index["revisions"])
        for flag in (1, "true", False, None):
            with self.assertRaisesRegex(ValueError, "resource set"):
                vfs._plan(self.provider, self.index | dict(layeredVfs=flag))
        self.assertFalse(self.layer.exists())

    def test_remove_exact_output_at_each_launch_without_recopying_the_layer(self):
        self.assertEqual(vfs._cache_leaf(b"{}"), "de664a766cb3968e.meta")
        self.prepare()
        before = self.receipt.read_bytes()
        with patch.object(vfs, "stage_layer", side_effect=AssertionError):
            for _ in range(3):
                path = self.generated()
                path.write_bytes(b"discarded output")
                path.with_suffix(".meta.tmp").write_bytes(b"interrupted")
                self.assertFalse(self.prepare())
                self.assertFalse(self.cache.exists())
                self.assertEqual(self.receipt.read_bytes(), before)

    def test_reject_foreign_cache_entries_and_links_before_any_change(self):
        self.prepare()
        valid = self.generated()
        valid.write_bytes(b"generated")
        for name in ("notes.txt", "0123456789abcdef.meta", valid.name.upper()):
            foreign = self.cache / name
            if foreign == valid:
                continue
            foreign.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                self.prepare()
            self.assertEqual(foreign.read_bytes(), b"keep")
            self.assertEqual(valid.read_bytes(), b"generated")
            foreign.unlink()
        (self.cache / "extra").mkdir()
        with self.assertRaises(ValueError):
            self.prepare()
        (self.cache / "extra").rmdir()
        source = self.root / "mine"
        source.write_bytes(b"mine")
        valid.unlink()
        valid.hardlink_to(source)
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(source.read_bytes(), b"mine")
        self.assertTrue(valid.samefile(source))

    def test_changed_patch_is_not_adopted_and_097_inventory_does_not_ignore_cache(self):
        self.prepare()
        generated = self.generated()
        generated.write_bytes(b"generated")
        with self.assertRaises(ValueError):
            vfs._inventory(self.layer)
        patch_path = self.layer / startup.PATCH
        patch_path.write_bytes(b"foreign patch")
        save(self.receipt, load(self.receipt) | {startup.PATCH: digest(patch_path)})
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(generated.read_bytes(), b"generated")

    def test_foreign_file_added_during_staging_is_preserved(self):
        self.prepare()
        previous = self.generated()
        previous.write_bytes(b"old")
        before = self.receipt.read_bytes()
        self.publish(["second"], [])
        stage = vfs.stage_layer

        def concurrent_edit(*args, **kwargs):
            result = stage(*args, **kwargs)
            (self.cache / "notes.txt").write_bytes(b"mine")
            return result

        with patch.object(vfs, "stage_layer", side_effect=concurrent_edit):
            with self.assertRaises(ValueError):
                self.prepare()
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(previous.read_bytes(), b"old")
        self.assertEqual((self.cache / "notes.txt").read_bytes(), b"mine")

    def test_replacement_rollback_and_uninstall(self):
        self.prepare()
        previous = self.generated()
        previous.write_bytes(b"old")
        before = self.receipt.read_bytes()
        self.publish(["second"], [])
        with patch("vehicle_runtime.core.save", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(previous.read_bytes(), b"old")
        self.assertTrue(self.prepare())
        self.assertFalse(self.cache.exists())
        self.assertFalse((self.layer / "common" / vfs.HANDLING).exists())
        self.assertFalse(self.prepare())
        self.generated().write_bytes(b"old")
        self.publish([], [])
        self.assertTrue(self.prepare())
        self.assertEqual(load(self.receipt), {})
        self.assertFalse(list(self.layer.iterdir()))
        self.assertFalse(self.prepare())
