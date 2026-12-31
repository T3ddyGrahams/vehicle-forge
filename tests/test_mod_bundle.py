# SPDX-License-Identifier: GPL-3.0-only
"""Private mod staging must fit on the receiving volume before heavy writes."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_layered_vfs import write_provider
from vehicle_runtime import catalogue, mod_bundle as bundle, player, stock_vfs as vfs


class ModStorage(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.pending = self.home / (".vf-install-" + "0" * 32) / "next"
        self.pending.mkdir(parents=True)
        self.layer = self.pending / "VehicleForge/runtime/mods"
        self.scratch = self.pending / ".compiled"

    def test_check_new_generation_before_runtime_or_compilation(self):
        for streamed in (True, False):
            with self.subTest(streamed=streamed), patch.object(player, "STREAM_CATALOGUE", streamed):
                self.check_new_generation_budget()

    def check_new_generation_budget(self):
        store = self.home / ("streamed" if player.STREAM_CATALOGUE else "installed")
        self.enterContext(patch.object(player, "MOD_PIN", "0" * 64))
        pair = dict(components=bundle.components(), mods=str(self.home))
        total = 0
        rows = []
        for model, private in (("primary", True), ("secondary", False)):
            folder = store / model
            folder.mkdir(parents=True)
            files = vfs.stream_keys([model], [model] if private else [])
            for name in files:
                (folder / name).write_bytes(name.encode())
                total += len(name)
            (folder / "startup.body").write_bytes(b"already installed")
            rows.append(dict(modelId=model, files=files, privateHandlingInfo=private))

        def prepare():
            bundle.prepare(self.pending, pair, None, lambda _: self.fail("compiled"), rows,
                           lambda _: None, lambda: False, store=store)

        with patch("shutil.disk_usage") as space, patch.object(bundle, "_runtime", side_effect=RuntimeError("runtime")):
            for links in (True, False):
                with self.subTest(links=links), patch.object(vfs, "can_link_aliases", return_value=links):
                    size = catalogue.size(player.STREAM_CATALOGUE)
                    need = size + max(32 * 1024**2, 2 * player.MOD_FOOTPRINT) + total * (1 if links else 2)
                    space.return_value.free = need - 1
                    with self.assertRaisesRegex(ValueError, "Insufficient free space"):
                        prepare()
                    self.assertEqual(list(self.pending.iterdir()), [])
                    space.return_value.free = need
                    with self.assertRaisesRegex(RuntimeError, "runtime"):
                        prepare()

    def test_compile_reserves_only_additions_to_scratch(self):
        resources = [("primary.zft", "1234"), ("primary_handlinginfo.zmt", "5678")]
        listing = "".join(f"{name}\t{key}{os.linesep}" for name, key in resources).encode()
        extra = catalogue.SIZE + 2 * len(listing) + len(b"recipes")
        for links in (True, False):
            with self.subTest(links=links), patch.object(vfs, "can_link_aliases", return_value=links):
                amount = bundle.compilation_reserve(self.scratch, 4000, b"handling", resources, b"recipes")
                self.assertEqual(amount, extra + (0 if links else 4000 + len(b"handling")))

    def test_session_keeps_room_for_catalogue_menu_resources_and_recipes(self):
        from vehicle_runtime.core import digest, save
        model = "primary"
        index = write_provider(self.scratch, [model], [])
        data = self.scratch / "engines.bin"
        data.write_bytes(b"engine recipes")
        index["nativeAudio"] = {model: dict(voice="sample", synthesis=1)}
        index["stagedFiles"][data.name] = digest(data)
        save(self.scratch / "index.json", index)
        folder = self.pending / "VehicleForge"
        folder.mkdir()
        rows = [dict(modelId=model, modelHash="0000000000000001",
                     identity=dict(manufacturer="", name="Example", version="1"))]
        with patch.object(vfs, "stage_layer", side_effect=ValueError("budget")) as stage:
            with self.assertRaisesRegex(ValueError, "budget"):
                bundle._session(folder, "host", None, self.scratch, rows, scratch=True, mounted=True)
        expected = catalogue.SIZE + (self.scratch / "resources.tsv").stat().st_size + data.stat().st_size
        self.assertEqual(stage.call_args.kwargs["reserve"], expected)

    def test_stream_adapter_requires_verified_v2_receipt(self):
        from vehicle_runtime import runtime_capability
        entry = self.pending / player.MOD_ENTRY
        entry.write_bytes(b"test entry")
        with patch.object(player, "MOD_PIN", player.digest(entry)), \
                patch.object(runtime_capability, "exported_function",
                             side_effect=lambda data, name: name == "VehicleForgeStreamCatalogue1"):
            with self.assertRaisesRegex(ValueError, "cannot verify"):
                bundle._entry(self.pending)
            entry.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "entry changed"):
                bundle._entry(self.pending)

    def test_stream_adapter_seals_one_resource_with_native_dimensions(self):
        self.seal_stream(direct=False)

    def test_move_direct_catalogue_once_into_the_same_stream_layout(self):
        self.seal_stream(direct=True)

    def seal_stream(self, *, direct):
        import zlib
        from vehicle_runtime import runtime_capability
        from vehicle_runtime.core import digest, save
        from vehicle_runtime.package_status import revision
        model = "primary"
        row = dict(modelId=model, modelHash="0000000000000001",
                   identity=dict(manufacturer="", name="Example", version="1"))
        entry = b"verified test entry"
        self.enterContext(patch.multiple(player, MOD_PIN=catalogue._sha(entry), FORGE_0910={}))
        pair = dict(components=bundle.components(), mods=str(self.home), hostSha256="a" * 64)
        source = self.home / "original/packs.rpf"
        source.parent.mkdir()
        source.write_bytes(b"original catalogue")
        payload = bytes(0x018e0000)
        packed = zlib.compress(payload)
        self.enterContext(patch.multiple(catalogue, START=0, SIZE=source.stat().st_size,
                                        ORIGINAL=digest(source), STORED=len(packed)))

        def runtime(temp, root, *args):
            (root / player.MOD_ENTRY).write_bytes(entry)
            self.layer.parent.mkdir(parents=True)

        def compile_set(runtime):
            index = write_provider(self.scratch, [model], [])
            resource = self.scratch / "startup.deflate"
            if direct:
                del index["stagedFiles"][resource.name]
                resource.unlink()
                catalogue.direct(source, self.scratch, payload, catalogue._sha(payload))
                resource = self.scratch / catalogue.STREAM_NAME
                self.inode = resource.stat().st_ino
            else:
                resource.write_bytes(packed)
            index["stagedFiles"][resource.name] = digest(resource)
            index.update(body=catalogue._sha(payload), revisions={model: revision(row)},
                         platePolicy=1, attachmentPolicy=1, importedMounts=[], nativeAudio={}, packageStore="test")
            save(self.scratch / "index.json", index)
            self.assertEqual(bundle.compilation_reserve(self.scratch, 0, None, [], None), len(payload) + 16)
            return self.scratch

        def exports(component, name):
            return component == entry and name in ("VehicleForgeSession2", "VehicleForgeStreamCatalogue1")

        with patch.object(bundle, "_runtime", runtime), patch.object(runtime_capability, "exported_function", exports):
            manifest = bundle.prepare(self.pending, pair, source, compile_set, [row], lambda _: None, lambda: False)
        target = self.layer / "vehicle_metadata.zmt"
        self.assertEqual(list(self.pending.rglob("vehicle_metadata.*")), [target])
        self.assertEqual(target.stat().st_size, 0x018e0010)
        if direct:
            self.assertEqual(target.stat().st_ino, self.inode)
            self.assertFalse(list(self.pending.rglob("startup.deflate")))
        with target.open("rb") as file:
            self.assertEqual(file.read(16), bytes.fromhex("52534338 031f0000 00008e01 03000000"))
        name = target.relative_to(self.pending).as_posix()
        self.assertEqual(manifest["files"][name], digest(target))
        receipt = (self.pending / "VehicleForge/session/ready.txt").read_text().splitlines()
        self.assertEqual(receipt[0], "VFSESSION2")
        self.assertEqual(receipt[4], digest(target))
        self.assertEqual(receipt[5], bundle._session_fingerprint(manifest["files"]))
        self.assertFalse(self.scratch.exists())
        self.assertEqual(source.read_bytes(), b"original catalogue")

    def test_direct_files_rejected_on_ordinary_and_fixed_paths(self):
        from vehicle_runtime.core import digest, save
        from vehicle_runtime.package_status import revision
        row = dict(modelId="fixture", modelHash="0000000000000001",
                   identity=dict(manufacturer="", name="Example", version="1"))
        index = write_provider(self.scratch, ["fixture"], [])
        stream = self.scratch / catalogue.STREAM_NAME
        (self.scratch / "startup.deflate").rename(stream)
        del index["stagedFiles"]["startup.deflate"]
        index["stagedFiles"][stream.name] = digest(stream)
        index["revisions"] = {"fixture": revision(row)}
        save(self.scratch / "index.json", index)
        for scratch, streamed in ((True, False), (False, True)):
            folder = self.pending / str(scratch)
            folder.mkdir()
            with self.assertRaisesRegex(ValueError, "verified stream adapter"):
                bundle._session(folder, "host", None, self.scratch, [row], scratch=scratch, streamed=streamed)
        self.layer.parent.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Unexpected startup resource"):
            vfs.stage_layer(self.scratch, self.layer, body=index["body"], revisions=index["revisions"])
        with self.assertRaisesRegex(ValueError, "private mod transaction"):
            vfs.stage_layer(self.scratch, self.layer, body=index["body"], revisions=index["revisions"], direct=True)
        self.assertFalse(self.layer.exists())

    def test_volume_without_links_needs_no_write_probe(self):
        with patch("vehicle_runtime.filesystem.volume_info", return_value=("exFAT", 0)), \
                patch.object(Path, "touch", side_effect=AssertionError):
            self.assertFalse(vfs.can_link_aliases(self.pending))

    def test_probe_handles_denied_links_without_leaving_files(self):
        with patch.object(Path, "hardlink_to", side_effect=OSError("unsupported")):
            self.assertFalse(vfs.can_link_aliases(self.pending))
        self.assertEqual(list(self.pending.iterdir()), [])

    def stage_inputs(self):
        self.layer.parent.mkdir(parents=True)
        index = write_provider(self.scratch, ["primary", "secondary"], ["primary"])
        aliases = sum(path.stat().st_size for path in (self.scratch / "sdk_addons").iterdir())
        return index, aliases

    def test_supported_links_share_each_stream_and_handling_catalogue(self):
        if not vfs.can_link_aliases(self.pending):
            self.skipTest("Test directory cannot create hardlinks")
        index, _ = self.stage_inputs()
        vfs.stage_layer(self.scratch, self.layer, body="verified", revisions=index["revisions"],
                        private_aliases=True, consume_scratch=True, reserve=catalogue.SIZE)
        common = self.layer / "common/sdk_addons"
        for stream in (self.layer / "stream/addon").iterdir():
            self.assertTrue(stream.samefile(common / stream.name))
            self.assertEqual(stream.stat().st_nlink, 2)
        self.assertTrue((common / "vehiclehandling").samefile(common / "vehiclehandling.zmt"))

    def test_full_vfs_budget_before_any_scratch_move(self):
        index, aliases = self.stage_inputs()
        reserve = catalogue.SIZE + (self.scratch / "resources.tsv").stat().st_size
        declaration = (self.scratch / vfs.layered_startup.PATCH).stat().st_size
        for consume in (True, False):
            for links in (True, False):
                expected = reserve + 1024**2 + (0 if links else aliases)
                if not consume:
                    expected += aliases + declaration
                with self.subTest(consume=consume, links=links), \
                        patch.object(vfs, "can_link_aliases", return_value=links), \
                        patch("vehicle_runtime.package_storage.require_space", side_effect=ValueError("budget")) as check:
                    with self.assertRaisesRegex(ValueError, "budget"):
                        vfs.stage_layer(self.scratch, self.layer, body="verified", revisions=index["revisions"],
                                        private_aliases=True, consume_scratch=consume, reserve=reserve)
                    check.assert_called_once_with(self.layer.parent, expected, "private VFS preparation")
                    self.assertFalse(self.layer.exists())

    def test_late_link_denial_budget_includes_every_remaining_alias_and_catalogue(self):
        index, aliases = self.stage_inputs()
        with patch.object(vfs, "can_link_aliases", return_value=True), \
                patch.object(Path, "hardlink_to", side_effect=OSError("link denied")), \
                patch("shutil.disk_usage") as space, patch.object(vfs, "copy_verified", side_effect=AssertionError):
            space.return_value.free = catalogue.SIZE + 1024**2 + aliases - 1
            with self.assertRaisesRegex(ValueError, "additional VFS paths"):
                vfs.stage_layer(self.scratch, self.layer, body="verified", revisions=index["revisions"],
                                private_aliases=True, consume_scratch=True, reserve=catalogue.SIZE)
        self.assertFalse(self.layer.exists())
