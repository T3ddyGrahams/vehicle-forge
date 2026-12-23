"""Local inputs only. No game resource is included or required."""
import hashlib
import json
import os
import struct
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project
import game_resources as res
import reference_data as refs
from vehicle_runtime import compatibility
from vehicle_runtime.platform_support import binary_name


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Discovery resolves Windows 8.3 aliases before returning resource paths.
        self.root = Path(tmp.name).resolve(strict=True)
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.title = self.root/"test.exe"
        self.title.write_bytes(b"synthetic build")
        self.cat = self.root/"unlabelled"
        self.cat.write_bytes(bytes(581576))
        self.xml = self.root/"original"
        self.xml.write_bytes(bytes(1594))
        for module, key, file in [(compatibility,"TITLE",self.title),
                                  (refs,"CATALOG_SHA",self.cat), (refs,"XML_SHA",self.xml)]:
            p = patch.object(module, key, res.digest(file))
            p.start()
            self.addCleanup(p.stop)

    def test_manual_xml_from_other_folder_is_verified_cached_and_reused(self):
        from resource_dialog import scan_resources
        other=self.root/"outside"
        other.mkdir()
        manual=other/"stock.xml"
        self.xml.rename(manual)
        game=self.root/"game"
        game.mkdir()
        self.title=self.title.rename(game/"test.exe")
        self.cat=self.cat.rename(game/"catalog")
        bad=other/"bad.meta"
        bad.write_bytes(b"invalid")
        with patch("resource_dialog.prepare") as prepare:
            with self.assertRaises(ValueError):
                scan_resources(str(game),"Default",manual_changeset=bad)
            self.assertFalse((res.home()/"GameData/VerifiedInputs").exists())
            row,_=scan_resources(str(game),"Default",manual_changeset=manual)
            cached=Path(row["changeset"])
            self.assertTrue(cached.is_relative_to(res.home()))
            self.assertEqual(cached.read_bytes(),manual.read_bytes())
            self.assertEqual(prepare.call_args.args[2],str(cached))
        row,notes=res.discover(game)
        self.assertEqual(Path(row["changeset"]),cached)
        self.assertTrue(any("Reused a verified workspace" in n for n in notes))

    def test_reuses_full_catalog_cached_from_provider(self):
        from provider_inputs import materialize
        catalog=materialize(self.cat.read_bytes(),res.digest(self.cat),".pso")
        game=self.root/"game"
        game.mkdir()
        self.title.rename(game/"test.exe")
        self.cat.unlink()
        self.xml.rename(game/"stock.meta")
        row,notes=res.discover(game)
        self.assertEqual(Path(row["catalog"]),catalog)
        self.assertTrue(any("Reused a verified workspace component catalog" in n for n in notes))

    def test_local_provider_requires_verified_stock_before_caching(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        self.xml.unlink()
        requests = []
        payload = bytes(1594)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(("127.0.0.1", 0), Handler) as server, patch.dict(
                os.environ, VEHICLE_FORGE_STOCK_PORT=str(server.server_port)):
            thread = Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            try:
                from provider_inputs import fetch_stock_changeset

                port = str(server.server_port)
                with self.assertRaisesRegex(ValueError, "Confirm authorization"):
                    fetch_stock_changeset(port)
                for options in ({}, {"authorized_provider_port": str(server.server_port + 1)}):
                    row, notes = res.discover(self.root, **options)
                    self.assertNotIn("changeset", row)
                    self.assertTrue(any("provider was not contacted" in n for n in notes))
                self.assertEqual(requests, [])
                for status, body in [(302, payload), (200, b"x"*1594), (200, payload)]:
                    row, notes = res.discover(self.root, authorized_provider_port=port)
                    if status == 200 and body == payload:
                        self.assertEqual(Path(row["changeset"]).read_bytes(), payload)
                    else:
                        self.assertNotIn("changeset", row)
                        self.assertFalse((res.home()/"GameData"/"VerifiedInputs").exists())
                        self.assertTrue(any("provider failed" in n for n in notes))
                res.discover(self.root)
                self.assertEqual(requests, ["/v1/stock/1.0.2.1/common/changesets/ccs_core_vehicle_nonrpf.meta"]*3)
            finally:
                server.shutdown()
                thread.join()

    def test_discover_and_ambiguity(self):
        fields, warnings = res.discover(self.root)
        self.assertFalse(warnings)
        self.assertEqual(Path(fields["title"]), self.title)
        self.assertEqual(Path(fields["catalog"]), self.cat)
        self.assertEqual(Path(fields["changeset"]), self.xml)
        self.assertIn("Missing packs.rpf", res.diagnostics(fields))
        (self.root/"duplicate.exe").write_bytes(self.title.read_bytes())
        row, notes = res.discover(self.root)
        self.assertNotIn("title", row)
        self.assertTrue(notes)

    def test_unmodified_archive_export_is_discovered_and_validated(self):
        export = bytes(1590)
        self.xml.write_bytes(export)
        checksum = hashlib.sha256(export).hexdigest()
        with patch.object(refs, "XML_EXPORT_SHA", checksum):
            row, _ = res.discover(self.root)
            self.assertEqual(Path(row["changeset"]), self.xml)
            self.assertEqual(refs.find_inputs(self.root), (self.cat, self.xml))
            self.assertEqual(refs.validated_input(self.xml, refs.changeset_checksums().values(),
                                                  "changeset"), export)
            self.xml.write_bytes(b"x" * len(export))
            row, _ = res.discover(self.root)
            self.assertNotIn("changeset", row)
            with self.assertRaises(ValueError):
                refs.validated_input(self.xml, refs.changeset_checksums().values(), "changeset")

    def test_scan_prepares_only_verified_clear_rpf9_stock_entry(self):
        import zlib
        from sixng_clear_changeset import CRYPTO, ENTRY, ROW

        self.xml.unlink()
        archive = self.title.with_name("common.rpf")
        payload = b"<fixture/>".ljust(1590)
        digest = hashlib.sha256(payload).hexdigest()
        with patch.object(refs, "XML_EXPORT_SHA", digest):
            for variant in ("protected-table", "protected-entry", "wrong-bytes", "clear"):
                with self.subTest(variant=variant):
                    # Two indexed columns. Only the fixture's stock row has a file.
                    rows_at = 0x40 + 48
                    table = (rows_at + (ROW + 1) * 2 + 7) & ~7
                    end = table + 24 + 64
                    offset = (end + 15) & ~15
                    toc = bytearray(offset)
                    toc[:4] = b"9FPR"
                    struct.pack_into("<II", toc, 4, end, end)
                    struct.pack_into("<HIHHI", toc, 0x1A, 0, 0, 2, 0, ROW + 1)
                    toc[0x2C] = 1
                    toc[0x2E] = 1 if variant == "protected-table" else 0
                    struct.pack_into("<QIIHH", toc, 0x40, ENTRY, 1, 0, 24, 0)
                    struct.pack_into("<QIIHH", toc, 0x58, CRYPTO, 1, 24, 64, 0)
                    toc[rows_at:table] = b"\xff" * (table - rows_at)
                    toc[rows_at + ROW * 2] = 0
                    if variant == "protected-entry":
                        toc[rows_at + ROW * 2 + 1] = 0
                    compressed = zlib.compress(payload if variant != "wrong-bytes" else b"x" * 1590, 9)
                    stored = (len(compressed) + 15) & ~15
                    struct.pack_into("<QQQ", toc, table, offset // 16, stored // 16, len(payload))
                    archive.write_bytes(toc + compressed.ljust(stored, b"\0"))
                    row, notes = res.discover(self.root)
                    cache = res.home() / "GameData" / "VerifiedInputs"
                    if variant == "clear":
                        self.assertEqual(Path(row["changeset"]).read_bytes(), payload)
                    else:
                        self.assertNotIn("changeset", row)
                        self.assertFalse(cache.exists())
                        if variant.startswith("protected"):
                            self.assertTrue(any("Confirm authorized resource processing" in note for note in notes))

    def test_protected_rpf9_reader_requires_this_scan_confirmation(self):
        self.xml.unlink()
        header = bytearray(0x40)
        header[:4] = b"9FPR"
        header[0x2E] = 1
        self.title.with_name("common.rpf").write_bytes(header)
        def authorized_reader(title):
            self.xml.write_bytes(bytes(1594))
            return self.xml
        with patch("native_changeset.prepare_protected_changeset", side_effect=authorized_reader) as reader:
            row, _ = res.discover(self.root)
            self.assertNotIn("changeset", row)
            reader.assert_not_called()
            row, notes = res.discover(self.root, authorized_protected_read=True)
            self.assertEqual(Path(row["changeset"]).read_bytes(), self.xml.read_bytes())
            self.assertTrue(Path(row["changeset"]).is_relative_to(res.home()))
            self.assertTrue(any("integrated SixNG" in note for note in notes))
            reader.assert_called_once_with(self.title)

    def test_network_source_uses_content_when_file_id_changes_per_open(self):
        import local_game_resources as local
        common=self.root/"common.rpf"
        common.write_bytes(b"first")
        stamps=iter([[5,10,20,30,i] for i in range(6)])
        with patch.object(local,"remote_path",return_value=True), \
                patch.object(local,"file_stamp",side_effect=lambda path:next(stamps)):
            first=local.source_stamp(common)
            self.assertEqual(local.source_stamp(common),first)
            common.write_bytes(b"other")
            self.assertNotEqual(local.source_stamp(common),first)

    def test_automatic_changeset_cache_invalidated_when_archive_changes(self):
        from local_game_resources import LocalGameResources
        from provider_inputs import materialize
        archive=self.title.with_name("common.rpf")
        archive.write_bytes(b"synthetic archive")
        provider=LocalGameResources(self.title)
        data=self.xml.read_bytes()
        path=materialize(data,hashlib.sha256(data).hexdigest(),".meta")
        provider._remember(path,"common.rpf",provider._origin("common.rpf"))
        self.assertEqual(provider.cached_changeset(),path)
        archive.write_bytes(b"changed archive")
        self.assertIsNone(provider.cached_changeset())
        previous={"title":str(self.title),"changeset":str(path)}
        row={"title":str(self.title)}
        res.reuse_selected_originals(row,previous)
        self.assertNotIn("changeset",row)

    def test_handling_cache_reuses_only_verified_current_source(self):
        from local_game_resources import LocalGameResources
        import handling_catalog
        archive=self.title.with_name("data.rpf")
        archive.write_bytes(b"synthetic handling archive")
        data=b"verified handling fixture"
        provider=LocalGameResources(self.title)
        with patch.object(handling_catalog,"STOCK",hashlib.sha256(data).hexdigest()), \
                patch.object(handling_catalog,"original",return_value=data) as original:
            self.assertEqual(provider.handling(),data)
            self.assertEqual(provider.handling(),data)
            original.assert_called_once_with(archive)
            archive.write_bytes(b"changed handling archive")
            self.assertEqual(provider.handling(),data)
            self.assertEqual(original.call_count,2)

    def test_unmodified_archive_export_in_provider_zip(self):
        import zipfile
        export = bytes(1590)
        self.xml.unlink()
        with zipfile.ZipFile(self.root/"provider.zip", "w") as archive:
            archive.writestr("common/000012290.xml", export)
        with patch.object(refs, "XML_EXPORT_SHA", hashlib.sha256(export).hexdigest()):
            row, _ = res.discover(self.root)
        self.assertEqual(Path(row["changeset"]).read_bytes(), export)

    def test_compatible_changeset_preserves_checked_document(self):
        import zipfile
        from hashlib import sha256

        canonical = (b"<?xml version='1.0' encoding='utf-8'?>\n"
                     b'<root><fileList><Item kind="test"><filename>common:/fixture</filename>'
                     b'</Item></fileList></root>')
        alternate = (b'\xef\xbb\xbf<root>\r\n  <fileList>\r\n  <Item kind=\'test\'>'
                     b'<filename>common:/fixture</filename></Item>\r\n  </fileList>\r\n</root>')
        named = self.root/"ccs_core_vehicle_nonrpf.xml"
        self.xml.unlink()
        named.write_bytes(alternate)
        with patch.object(refs, "CHANGESET_CANONICAL_SHA", sha256(canonical).hexdigest()):
            row, _ = res.discover(self.root)
            self.assertEqual(Path(row["changeset"]), named)
            self.assertEqual(refs.find_inputs(self.root), (self.cat, named))
            self.assertEqual(refs.validated_changeset(named), canonical)
            self.assertIn("Verified the original ccs_core_vehicle_nonrpf.meta.", res.diagnostics(row))
            for invalid in (alternate.replace(b"common:/fixture", b"common:/tampered"),
                            alternate.replace(b"kind='test'", b"kind='other'"),
                            alternate.replace(b'<root>', b'<!DOCTYPE root><root>'),
                            b' '*(refs.CHANGESET_LIMIT+1)):
                with self.subTest(invalid=invalid[:80]), self.assertRaises(ValueError):
                    refs.changeset_from_bytes(invalid)
            named.unlink()
            with zipfile.ZipFile(self.root/"provider.zip", "w") as archive:
                archive.writestr("changesets/ccs_core_vehicle_nonrpf.meta", alternate)
            bundled, _ = res.discover(self.root)
            self.assertEqual(Path(bundled["changeset"]).read_bytes(), canonical)

    def test_cache_isolation_and_removal(self):
        row, _ = res.discover(self.root)
        res.save("Alpha", row)
        first = res.cache_path()
        res.write_json(first, {"stock": ["synthetic"]})
        res.save("Beta", dict(row, title=str(self.root/"another.exe")))
        self.assertFalse(res.has_index(res.home()))
        res.save("Alpha", row)
        self.assertEqual(refs.stock_ids(res.home()), ["synthetic"])
        res.save("Alpha", {}, remove=True)
        self.assertFalse(res.has_index(res.home()))
        self.assertTrue(first.exists())
        self.assertTrue(self.title.exists())

    def test_failed_preparation_keeps_prior_cache(self):
        row, _ = res.discover(self.root)
        res.save("Stable", row)
        dest = res.cache_path()
        res.write_json(dest, {"stock": ["untouched"]})
        for name in ("levels.rpf", "packs.rpf"):
            (self.root/name).touch()
        with patch("resource_packer.ResourcePacker.extract_streams",side_effect=ValueError("bad archive")):
            with self.assertRaisesRegex(ValueError, "bad archive"):
                refs.prepare(self.title, self.cat, self.xml, profile=row)
        self.assertEqual(refs.stock_ids(res.home()), ["untouched"])
        self.assertEqual(list((res.home()/"References").iterdir()), [])

    def test_bad_version_and_nonabsolute_path(self):
        with self.assertRaisesRegex(ValueError, "absolute"):
            res.save("Bad", {"title":"../outside.exe"})
        res.write_json(res.home()/"GameData"/"profiles-v1.json", {"schema":2})
        with self.assertRaisesRegex(ValueError, "Invalid resource"):
            res.read()
        self.assertFalse(res.has_index(res.home()))

    def test_never_generate_in_checkout(self):
        (self.root/".git").mkdir()
        with self.assertRaisesRegex(ValueError, "outside Git"):
            res.save("Unsafe", {})

    def test_offline_export(self):
        example = Path(__file__).resolve().parents[1]/"examples/kiri86/kiri86.vehicle"
        data = json.loads(example.read_text())
        data["source"] = str(example.with_suffix(".glb"))
        with patch.object(project,"HOME",res.home()), patch.object(project,"LIB",self.root/"Installed"):
            project.export(data, self.root/"source.vadd")
            self.assertTrue((self.root/"source.vadd").is_file())

    def test_resource_dialog_can_close_after_async_discovery(self):
        from PySide6.QtWidgets import QApplication, QMessageBox
        from PySide6.QtCore import QEventLoop, QTimer
        from resource_dialog import Resources
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"), \
                patch("resource_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            app = QApplication.instance() or QApplication([])
            editor = Resources(None)
            editor.fields["directory"].setText(str(self.root))
            editor.start("discover")
            loop = QEventLoop()
            editor.task.finished.connect(loop.quit)
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            timer.start(10000)
            loop.exec()
            timer.stop()
            app.processEvents()
            self.assertIsNone(editor.task)
            self.assertEqual(editor.fields["title"].text(), str(self.title))
            self.assertTrue(editor.close())

    def test_regeneration_is_transactional(self):
        row, _ = res.discover(self.root)
        for file in ("levels.rpf", "packs.rpf"):
            (self.root/file).touch()
        res.save("Synthetic", row)
        with patch("resource_packer.ResourcePacker.extract_streams", return_value=(None,[b"x"]*4)), \
                patch("resource_packer.ResourcePacker.stored_vehicle_fragment",return_value=b"synthetic"), \
                patch.object(refs,"generate",side_effect=lambda folder:dict(source=str(folder),records={},schema=1,build=res.BUILD)), \
                patch.object(refs,"stock_index",return_value=[str(i) for i in range(327)]):
            refs.prepare(self.title, self.cat, self.xml, profile=row)
            first=res.cache_path().read_bytes()
            with patch.object(res,"write_json",side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError,"disk full"):
                    refs.prepare(self.title,self.cat,self.xml,profile=row)
            self.assertEqual(res.cache_path().read_bytes(),first)
            self.assertEqual(len(list((res.home()/"References").iterdir())),1)
            (self.root/"packs.rpf").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"Original game files changed"):
                refs.environment(res.home())

    def test_interrupted_preparation_retains_last_verified_reference_set(self):
        row,_=res.discover(self.root)
        for file in ("levels.rpf","packs.rpf"):
            (self.root/file).touch()
        res.save("Synthetic",row)
        with patch("resource_packer.ResourcePacker.extract_streams",return_value=(None,[b"x"]*4)) as streams, \
                patch("resource_packer.ResourcePacker.stored_vehicle_fragment",return_value=b"synthetic"), \
                patch.object(refs,"generate",side_effect=lambda folder:dict(source=str(folder),records={},schema=1,build=res.BUILD)), \
                patch.object(refs,"stock_index",return_value=[str(i) for i in range(327)]):
            refs.prepare(self.title,self.cat,self.xml,profile=row)
            before=res.cache_path().read_bytes()
            streams.side_effect=KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                refs.prepare(self.title,self.cat,self.xml,profile=row)
            self.assertEqual(res.cache_path().read_bytes(),before)
            self.assertEqual(len(list((res.home()/"References").iterdir())),1)
            streams.side_effect=None
            refs.prepare(self.title,self.cat,self.xml,profile=row)
            self.assertEqual(len(refs.stock_ids(res.home())),327)

    def test_verified_reference_preparation_reuses_unchanged_sources(self):
        import handling_catalog
        row,_=res.discover(self.root)
        for file in ("levels.rpf","packs.rpf","data.rpf"):
            (self.root/file).touch()
        res.save("Synthetic",row)
        handling=b"handling fixture"
        with patch("resource_packer.ResourcePacker.extract_streams",return_value=(None,[b"x"]*4)) as read_streams, \
                patch("resource_packer.ResourcePacker.stored_vehicle_fragment",return_value=b"synthetic"), \
                patch.object(refs,"generate",side_effect=lambda folder:dict(source=str(folder),records={},schema=1,build=res.BUILD)), \
                patch.object(refs,"stock_index",return_value=[str(i) for i in range(327)]), \
                patch.object(handling_catalog,"STOCK",hashlib.sha256(handling).hexdigest()), \
                patch.object(handling_catalog,"original",return_value=handling):
            refs.prepare(self.title,self.cat,self.xml,profile=row,reuse=True)
            count=read_streams.call_count
            self.assertTrue(refs.handling_ready(res.home()))
            first=res.cache_path().read_bytes()
            refs.prepare(self.title,self.cat,self.xml,profile=row,reuse=True)
            self.assertEqual(read_streams.call_count,count)
            self.assertEqual(res.cache_path().read_bytes(),first)

    def test_provider_bundle_reassembles_verified_sections(self):
        import provider_inputs
        import zipfile
        cat = self.cat.read_bytes()
        xml = self.xml.read_bytes()
        self.cat.unlink()
        self.xml.unlink()
        with zipfile.ZipFile(self.root/"provider.zip", "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("a", cat[:458752])
            z.writestr("b", cat[458752:])
            z.writestr("common/changesets/ccs_core_vehicle_nonrpf.meta", xml)
            z.writestr("../never-written", b"untrusted")
        with patch.object(provider_inputs, "PREFIX",hashlib.sha256(cat[:458752]).hexdigest()), \
             patch.object(provider_inputs, "SUFFIX",hashlib.sha256(cat[458752:]).hexdigest()):
            row, notes = res.discover(self.root)
        for key, expected in (("catalog",cat), ("changeset",xml)):
            p = Path(row[key])
            self.assertEqual(p.parent, res.home()/"GameData"/"VerifiedInputs")
            self.assertEqual(p.read_bytes(), expected)
        self.assertIn("Reassembled both verified catalog sections.", notes)
        self.assertFalse((self.root.parent/"never-written").exists())

    def test_provider_export_populates_native_gates_with_synthetic_streams(self):
        import sys
        import zipfile
        import zlib

        import provider_inputs
        original_cat = self.cat.read_bytes()
        original_xml = bytes(1590)
        self.cat.unlink()
        self.xml.unlink()
        exports = self.root/"exports"
        exports.mkdir()
        (exports/"000012290.xml").write_bytes(original_xml)
        with zipfile.ZipFile(exports/"provider.zip", "w", zipfile.ZIP_DEFLATED) as export:
            export.writestr("provider/catalog-prefix", original_cat[:458752])
            export.writestr("provider/catalog-suffix", original_cat[458752:])
        payload = b"synthetic stream framing"
        stored = zlib.compress(payload)
        (self.root/"levels.rpf").write_bytes(stored)
        (self.root/"packs.rpf").write_bytes(stored)
        layout = {"vehicle-info.bin": {"archive": "packs.rpf", "streams": [{
            "offset": 0, "stored": len(stored), "decoded": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }]}}
        (self.root/"streams.json").write_text(json.dumps(layout))
        self.enterContext(patch.object(provider_inputs, "PREFIX", hashlib.sha256(original_cat[:458752]).hexdigest()))
        self.enterContext(patch.object(provider_inputs, "SUFFIX", hashlib.sha256(original_cat[458752:]).hexdigest()))
        self.enterContext(patch.object(refs, "XML_EXPORT_SHA", hashlib.sha256(original_xml).hexdigest()))
        row, notes = res.discover(self.root)
        self.assertIn("Reassembled both verified catalog sections.", notes)

        with patch.object(refs, "__file__", str(self.root/"reference_data.py")), \
                patch.object(refs, "generate", side_effect=lambda folder: dict(
                    source=str(folder), records={}, schema=1, build=res.BUILD)), \
                patch.object(refs, "stock_index", return_value=[str(i) for i in range(327)]):
            refs.prepare(row["title"], row["catalog"], row["changeset"], profile=row)
        res.save("Provider", row)
        tools = res.home()/"tools"
        tools.mkdir()
        (tools/binary_name("vehicle-texture-dictionary")).touch()
        with patch.object(sys, "_MEIPASS", str(res.home()), create=True):
            result = refs.environment(res.home())
        self.assertEqual(Path(result["catalog"]).read_bytes(), original_cat)
        self.assertEqual(Path(result["changeset"]).read_bytes(), original_xml)
        self.assertEqual(Path(result["catalog"]).with_name("vehicle-info.bin").read_bytes(), payload)

    def test_catalog_prefix_is_prepared_from_verified_clear_streams(self):
        import provider_inputs
        import zlib

        self.cat.unlink()
        section = bytes(65536)
        stored = zlib.compress(section)
        levels = self.root/"levels.rpf"
        archive = bytearray()
        streams = []
        for _ in range(7):
            streams.append(dict(offset=len(archive), stored=len(stored), decoded=len(section),
                                sha256=hashlib.sha256(section).hexdigest()))
            archive.extend(stored)
            archive.extend(bytes(-len(archive) % 16))
        levels.write_bytes(archive)
        prefix = section * len(streams)
        (self.root/"catalog-prefix.json").write_text(json.dumps({"streams": streams}))
        with patch.object(provider_inputs, "__file__", str(self.root/"provider_inputs.py")), \
                patch.object(provider_inputs, "PREFIX", hashlib.sha256(prefix).hexdigest()):
            row, notes = res.discover(self.root)
            self.assertEqual(Path(row["catalog"]).read_bytes(), prefix)
            self.assertIn("Prepared the verified component catalog prefix from levels.rpf.", notes)
            self.assertIn("Verified the component catalog input.", res.diagnostics(row))
            Path(row["catalog"]).unlink()
            levels.write_bytes(archive[:-16])
            row, notes = res.discover(self.root)
        self.assertNotIn("catalog", row)
        self.assertTrue(any("does not expose the verified catalog" in note for note in notes))

    def test_donor_link_rejects_unverified_catalog_prefix(self):
        from component_catalog import link_donor_info

        with self.assertRaisesRegex(ValueError, "Unexpected component catalog prefix"):
            link_donor_info(b"", bytes(458752), "fixture")

    def test_unverified_bundle_never_supplies_inputs(self):
        import zipfile
        self.cat.unlink()
        self.xml.unlink()
        with zipfile.ZipFile(self.root/"bad.zip","w") as z:
            z.writestr("catalog.pso", b"x"*581576)
            z.writestr("changeset.meta", b"x"*1594)
        (self.root/"protected.rpf").write_bytes((self.root/"bad.zip").read_bytes())
        row, notes = res.discover(self.root)
        self.assertNotIn("catalog",row)
        self.assertNotIn("changeset",row)
        self.assertFalse(res.home().exists())

    def test_partial_setup_never_authorizes_native_startup(self):
        self.cat.unlink()
        self.xml.unlink()
        row, _ = res.discover(self.root)
        for file in ("levels.rpf","packs.rpf"):
            (self.root/file).touch()
        with patch("resource_packer.ResourcePacker.extract_streams",return_value=(None,[b"x"]*4)), \
                patch("resource_packer.ResourcePacker.stored_vehicle_fragment",return_value=b"fixture"), \
                patch.object(refs,"generate",side_effect=lambda folder:dict(source=str(folder),records={},schema=1,build=res.BUILD)), \
                patch.object(refs,"stock_index",return_value=[str(i) for i in range(327)]):
            refs.prepare(row["title"],"","",profile=row,allow_partial=True)
        res.save("Trial",row)
        self.assertEqual(len(refs.stock_ids(res.home())),327)
        with self.assertRaisesRegex(ValueError,"catalog PSO and ccs_core_vehicle_nonrpf.meta"):
            refs.environment(res.home())

    def test_compile_gate_without_startup_xml(self):
        import sys
        base=res.home()
        folder=base/"References"/"trial"
        folder.mkdir(parents=True,exist_ok=True)
        cache=refs.settings(base)
        cache.parent.mkdir(parents=True,exist_ok=True)
        import json
        cache.write_text(json.dumps(dict(schema=1,build=res.BUILD,source=str(folder),title=str(self.title))))
        tools=base/"tools"
        tools.mkdir(exist_ok=True)
        (tools/binary_name("vehicle-texture-dictionary")).touch()
        with patch.object(sys,"_MEIPASS",str(base),create=True):
            with self.assertRaisesRegex(ValueError,"catalog PSO"):
                refs.environment(base,compile_only=True)
            catalog=folder/"catalog.pso"
            catalog.write_bytes(self.cat.read_bytes())
            self.assertIsNone(refs.environment(base,compile_only=True)["changeset"])
            with self.assertRaisesRegex(ValueError,"nonrpf"):
                refs.environment(base)
            (folder/"changeset.meta").write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                refs.environment(base)
            catalog.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                refs.environment(base,compile_only=True)

    def test_runner_display_preserves_profile_identity(self):
        from vehicle_runtime import runners
        self.assertEqual(runners.REFERENCE,"reference")
        self.assertEqual(runners.label("reference"),"LARP City")
        for digest,(name,abi) in runners.HOSTS.items():
            with patch.object(runners,"directory",return_value=self.root), patch.object(runners,"executable",return_value=self.title), patch.object(runners,"digest",return_value=digest):
                result=runners.inspect("reference")
            self.assertEqual(result["abi"],abi)
            self.assertEqual(result["name"],"LARP City" if name=="Series-X reference" else name)

    def test_rescan_reuses_only_verified_originals_for_same_title(self):
        existing, _ = res.discover(self.root)
        export = self.root/"GameData"
        export.mkdir()
        title = export/self.title.name
        self.title.rename(title)
        existing["title"] = str(title)
        res.save("Same title", existing)
        row, notes = res.discover(export)
        self.assertNotIn("catalog", row)
        self.assertNotIn("changeset", row)
        previous = res.read()["profiles"]["Same title"]
        self.assertEqual(len(res.reuse_selected_originals(row, previous)), 2)
        self.assertEqual(row["catalog"], str(self.cat))
        self.assertEqual(row["changeset"], str(self.xml))

        self.xml.write_bytes(b"modified")
        row, _ = res.discover(export)
        self.assertIn("has changed", " ".join(res.reuse_selected_originals(row, previous)))
        self.assertNotIn("changeset", row)

        other = self.root/"Other"
        other.mkdir()
        (other/title.name).write_bytes(title.read_bytes())
        row, _ = res.discover(other)
        self.assertEqual(res.reuse_selected_originals(row, previous), [])
        self.assertNotIn("catalog", row)

    def test_advanced_catalog_without_xml_prepares_compile_cache(self):
        import sys
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QEventLoop, QTimer
        from resource_dialog import Resources
        for file in ("levels.rpf", "packs.rpf"):
            (self.root/file).touch()
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"), \
                patch("resource_packer.ResourcePacker.extract_streams", return_value=(None, [b"x"]*4)), \
                patch("resource_packer.ResourcePacker.stored_vehicle_fragment", return_value=b"fixture"), \
                patch.object(refs, "generate", side_effect=lambda folder: dict(
                    source=str(folder), records={}, schema=1, build=res.BUILD)), \
                patch.object(refs, "stock_index", return_value=[str(i) for i in range(327)]):
            app = QApplication.instance() or QApplication([])
            editor = Resources(None)
            self.addCleanup(editor.close)
            editor.fields["title"].setText(str(self.title))
            editor.fields["catalog"].setText(str(self.cat))
            editor.start("prepare")
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            editor.task.finished.connect(loop.quit)
            timer.start(10000)
            loop.exec()
            timer.stop()
            app.processEvents()
            self.assertIsNone(editor.task)
            self.assertIn("for installation and native startup", editor.output.toPlainText().lower())

        tools = res.home()/"tools"
        tools.mkdir()
        (tools/binary_name("vehicle-texture-dictionary")).touch()
        with patch.object(sys, "_MEIPASS", str(res.home()), create=True):
            result = refs.environment(res.home(), compile_only=True)
            self.assertEqual(Path(result["catalog"]).read_bytes(), self.cat.read_bytes())
            with self.assertRaisesRegex(ValueError, "ccs_core_vehicle_nonrpf"):
                refs.environment(res.home())

    def test_folder_selection_prepares_without_manual_selection(self):
        from PySide6.QtWidgets import QApplication, QMessageBox
        from PySide6.QtCore import QEventLoop,QTimer
        from resource_dialog import Resources
        with patch.dict(os.environ,QT_QPA_PLATFORM="offscreen"), \
                patch("resource_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                patch("resource_dialog.QFileDialog.getExistingDirectory",return_value=str(self.root)), \
                patch("resource_dialog.prepare") as prepare, \
                patch("runner_setup.check_build_tools",return_value=True), \
                patch("tools.setup_sources.encoder_path",return_value=self.root/"missing-helper.exe"), \
                patch("tools.setup_sources.prepare_encoder") as build_helper:
            app = QApplication.instance() or QApplication([])
            editor=Resources(None)
            self.assertTrue(editor.advanced.isHidden())
            loop=QEventLoop()
            editor.browse("directory")
            editor.task.finished.connect(loop.quit)
            timer=QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            timer.start(10000)
            loop.exec()
            timer.stop()
            app.processEvents()
            self.assertIsNone(editor.task)
            build_helper.assert_called_once()
            prepare.assert_called_once()
            self.assertEqual(prepare.call_args.args,tuple(map(str,(self.title,self.cat,self.xml))))
            self.assertEqual(res.read()["active"],"Default")
            editor.close()
