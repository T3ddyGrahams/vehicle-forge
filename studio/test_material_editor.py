"""Material inspector regression tests. No game files, visible windows or driver required."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import Qt, QMimeData, QUrl
from PySide6.QtWidgets import QApplication

import main
from automotive import plan
from gta5_paint import linear
from material_edits import apply
from material_editor import compiled_report
from material_textures import imported_texture, load_image, qimage, references, TexturePreview


class MaterialEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for setting in (patch("main._verify_offline", True),
                        patch("workspace.HOME", self.root),
                        patch("studio_library.HOME", self.root),
                        patch("activity.read_task", lambda parent, title, read: read())):
            setting.start()
            self.addCleanup(setting.stop)
        self.ui = ui = main.Studio()
        ui.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(ui.deleteLater)
        self.assertTrue(ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle"))
        self.e = ui.material_editor
        self.cfg = ui.p["config"]
        self.initial = deepcopy(self.cfg)
        self.source = deepcopy(self.e.original)

    def test_vehicle_colour_opt_in_has_undo_and_protects_lamps(self):
        e, ui = self.e, self.ui
        ui.material.activated.emit(0)
        self.assertTrue(e.binding.isEnabled())
        e.bind_paint(1)
        self.assertEqual(self.cfg["body_paint"], {"0":dict(name=e.row()["name"],channel="primary")})
        self.assertEqual(e.binding.currentIndex(),1)
        ui.view.history(False)
        self.assertNotIn("body_paint",self.cfg)
        ui.view.history(True)
        self.assertEqual(e.binding.currentIndex(),1)
        self.assertFalse(e.commit(dict(body_paint=self.cfg["body_paint"],
                                       material_overrides={e.row()["name"]:"light"})))
        self.assertTrue(e.warning.text())
        e.restore()
        self.assertNotIn("body_paint",self.cfg)
        self.assertEqual(e.binding.currentIndex(),0)

    def test_numeric_colour_spaces_and_slider_transaction(self):
        e, ui = self.e, self.ui
        ui.material.activated.emit(0)
        selection = ui.view.selection
        parts = ui.view.parts
        before = ui.saved
        self.assertIsNot(e.original, ui.doc)
        colour = e.controls["baseColorFactor"]
        with patch.object(ui.view, "material_changed", wraps=ui.view.material_changed) as redraw:
            colour.fields[0].setValue(128)
            self.assertAlmostEqual(e.row()["linear"][0], linear(128))
            self.assertTrue(redraw.called)
        self.assertEqual(selection, ui.view.selection)
        self.assertIs(parts, ui.view.parts)
        e.space.setCurrentIndex(1)
        self.assertAlmostEqual(colour.fields[0].value(), linear(128), places=4)
        colour.fields[1].setValue(.125)
        colour.fields[3].setValue(.35)
        self.assertEqual(e.row()["linear"][1], .125)
        self.assertEqual(e.row()["linear"][3], .35)
        self.assertEqual(ui.saved, before)
        self.assertNotEqual(json.dumps(ui.p, sort_keys=True), before)
        old = e.row()["roughness"]
        slider = e.controls["roughnessFactor"].slider
        count = len(ui.edits)
        slider.sliderPressed.emit()
        for i in range(610, 700):
            slider.setValue(i)
        slider.sliderReleased.emit()
        self.assertEqual(len(ui.edits), count + 1)
        self.assertAlmostEqual(e.row()["roughness"], .699)
        ui.view.history(False)
        self.assertAlmostEqual(e.row()["roughness"], old)
        ui.view.history(True)
        self.assertAlmostEqual(e.row()["roughness"], .699)
        e.controls["roughnessFactor"].reset.click()
        self.assertAlmostEqual(e.row()["roughness"], old)
        self.assertEqual(e.original, self.source)
        e.restore()
        self.assertEqual(self.cfg, self.initial)

    def test_cancel_picker_and_source_comparison_preserve_edits(self):
        e = self.e
        e.change("metallicFactor", .123)
        before = deepcopy(self.cfg)
        count = len(self.ui.edits)
        colour = e.controls["baseColorFactor"]
        colour.begin.emit()
        colour.changed.emit([.8, .2, .5, 1])
        colour.cancelled.emit()
        colour.finish.emit()
        self.assertEqual(before, self.cfg)
        self.assertEqual(count, len(self.ui.edits))
        e.set_source_preview(True)
        self.assertFalse(e.panel.isEnabled())
        self.assertEqual(e.material(), self.source["materials"][0])
        e.set_source_preview(False)
        self.assertTrue(e.panel.isEnabled())
        self.assertAlmostEqual(e.row()["metallic"], .123)
        self.assertEqual(before, self.cfg)
        self.assertEqual(count, len(self.ui.edits))

    def test_reduced_glass_updates_on_undo_and_source_without_syncing_other_controls(self):
        ui, editor = self.ui, self.e
        ui.select_material(0)
        role = editor.row()["role"]
        model = ui.p["model"]
        ui.fields["model"].setText("pending_field")
        ui.lod.setCurrentIndex(3)
        seen = []
        scene = main.scene
        def display(doc, blob, cfg, tier, **kwargs):
            self.assertEqual(tier, 3)
            self.assertIs(kwargs["source_doc"], editor.original)
            seen.append(kwargs["rows"][0]["role"])
            # Exercise the actual editor and preview path on a source-only
            # installation. Tier-specific reduction is tested in GlassPreview.
            return scene(doc, blob, cfg, 0, **kwargs)

        with patch("main.scene", side_effect=display), patch.object(ui, "sync", wraps=ui.sync) as sync:
            ui.override.setCurrentIndex(ui.override.findData("glass"))
            ui.apply_role()
            ui.view.history(False)
            ui.view.history(True)
            editor.set_source_preview(True)
            editor.set_source_preview(False)
            editor.change("baseColorFactor", [.25,.5,.75,.9])
            self.assertEqual(seen, ["glass", role, "glass", role, "glass"])
            sync.assert_not_called()
        self.assertEqual(ui.fields["model"].text(), "pending_field")
        self.assertEqual(ui.p["model"], model)

    def test_role_search_real_hash_glass_emission_and_restore(self):
        e, ui = self.e, self.ui
        combo = ui.override
        self.assertTrue(combo.isEditable())
        self.assertEqual(combo.completer().filterMode(), Qt.MatchContains)
        combo.setCurrentIndex(combo.findData("glass"))
        combo.activated.emit(combo.currentIndex())
        self.assertEqual(e.row()["shader"], "fa9cc069")
        self.assertTrue(e.controls["metallicFactor"].isHidden())
        self.assertIn("opacity", e.controls["baseColorFactor"].title.text())
        e.role_reset.click()
        self.assertEqual(self.cfg, self.initial)
        combo.setCurrentIndex(combo.findData("light"))
        combo.activated.emit(combo.currentIndex())
        self.assertEqual(e.row()["shader"], "5a693bbe")
        self.assertFalse(e.controls["emissiveFactor"].isHidden())
        e.role_reset.click()
        self.assertEqual(self.cfg, self.initial)
        combo.setCurrentIndex(combo.findData("light"))
        combo.activated.emit(combo.currentIndex())
        e.change("emissiveStrength", 3.5)
        e.change("emissiveFactor", [.5, .25, .1])
        self.assertAlmostEqual(e.row()["emission"][1], .875)
        e.role_reset.click()
        self.assertAlmostEqual(e.row()["emission"][1], .875)
        e.restore()
        self.assertEqual(self.cfg, self.initial)
        self.assertEqual(self.source, e.original)

    def test_shared_copy_assignment_history_and_project_roundtrip(self):
        e, ui = self.e, self.ui
        original_count = len(ui.view.rows)
        self.assertGreater(e.surfaces.count(), 1)
        ui.material.activated.emit(0)
        e.change("roughnessFactor", .27)
        e.surfaces.item(0).setSelected(True)
        a, b = e.surfaces.item(0).data(Qt.UserRole)
        e.duplicate()
        self.assertEqual(len(ui.material_items), original_count + 1)
        self.assertEqual(e.index, original_count)
        self.assertEqual(ui.view.selection, {("material", original_count)})
        self.assertEqual(ui.doc["meshes"][a]["primitives"][b]["material"], original_count)
        self.assertEqual(e.surfaces.count(), 1)
        self.assertAlmostEqual(e.row()["roughness"], .27)
        self.assertEqual(self.source, e.original)
        e.change("roughnessFactor", .19)
        self.assertAlmostEqual(ui.view.rows[0]["roughness"], .27)
        ui.view.history(False)
        ui.view.history(False)
        self.assertEqual(len(ui.material_items), original_count)
        self.assertEqual(ui.view.selection, {("material", 0)})
        self.assertEqual(ui.doc["meshes"][a]["primitives"][b]["material"], 0)
        ui.view.history(True)
        ui.view.history(True)
        self.assertAlmostEqual(e.row()["roughness"], .19)
        ui.sync()
        path = self.root / "example.vehicle"
        main.save(path, ui.p)
        ui.saved = json.dumps(ui.p, sort_keys=True)
        self.assertTrue(ui.open(path))
        e.show(original_count)
        self.assertAlmostEqual(e.row()["roughness"], .19)
        self.assertEqual(e.surfaces.count(), 1)
        self.assertEqual(e.original, self.source)

    def test_texture_replacement_channel_inspection_uv_removal_restore(self):
        e, ui = self.e, self.ui
        path = self.root / "sample.png"
        Image.new("RGBA", (7, 5), (37, 91, 123, 221)).save(path)
        image = imported_texture(path)
        original_refs = references(e.material())
        e.texture("baseColorTexture", image)
        index = references(e.material())["baseColorTexture"]
        pixels, info = load_image(e.source, ui.doc, ui.data, index)
        self.assertIn("7 × 5", info)
        for channel, expected in zip("RGBA", (37, 91, 123, 221)):
            self.assertEqual(qimage(pixels, channel).pixelColor(0, 0).red(), expected)
        e.texture("normalTexture", image)
        self.assertEqual(references(e.material())["normalTexture"], index)
        e.change("normalScale", .6)
        e.change("uvScale", [1.25, 2.5])
        e.change("uvOffset", [-.2, .1])
        normal = e.material()["normalTexture"]
        self.assertEqual(normal["scale"], .6)
        self.assertEqual(normal["extensions"]["KHR_texture_transform"], {"offset": [-.2, .1], "scale": [1.25, 2.5]})
        e.texture("baseColorTexture", None)
        self.assertNotIn("baseColorTexture", references(e.material()))
        self.assertIn("normalTexture", references(e.material()))
        e.texture("baseColorTexture", restore=True)
        self.assertEqual(original_refs.get("baseColorTexture"), references(e.material()).get("baseColorTexture"))
        e.restore()
        self.assertEqual(self.cfg, self.initial)
        self.assertEqual(self.source, e.original)
        invalid = self.root / "fake.png"
        invalid.write_text("invalid")
        with self.assertRaises((ValueError, OSError)):
            imported_texture(invalid)

    def test_drop_accepts_one_local_image_only(self):
        class Drop:
            data = QMimeData()
            def mimeData(self):
                return self.data
        event = Drop()
        file = QUrl.fromLocalFile(str(self.root / "image.JPG"))
        for urls in ([QUrl("https://example.invalid/a.png")], [file, file], [QUrl.fromLocalFile("text.txt")]):
            event.data.setUrls(urls)
            self.assertIsNone(TexturePreview.local_file(event))
        event.data.setUrls([file])
        self.assertTrue(TexturePreview.local_file(event).endswith(".JPG"))

    def test_preview_only_fields_and_conditional_parameters(self):
        e = self.e
        e.change("alphaMode", "MASK")
        self.assertFalse(e.controls["alphaCutoff"].isHidden())
        e.change("alphaCutoff", .33)
        e.change("specularColorFactor", [.1, .2, .3])
        self.assertIn("alphaCutoff", e.diagnostic.text())
        self.assertIn("specularColorFactor", e.diagnostic.text())
        self.assertAlmostEqual(e.material()["alphaCutoff"], .33)
        compiled = apply(self.source, self.cfg)
        self.assertNotIn("alphaCutoff", compiled["materials"][0])
        e.restore()
        self.assertTrue(e.controls["alphaCutoff"].isHidden())

    def test_finish_defaults_reach_native_input_and_restore(self):
        e, ui = self.e, self.ui
        combo = ui.override
        combo.setCurrentIndex(combo.findData("rubber"))
        combo.activated.emit(combo.currentIndex())
        self.assertEqual((e.row()["metallic"], e.row()["roughness"]), (0., .85))
        self.assertEqual(e.material(), apply(self.source, self.cfg)["materials"][e.index])
        e.change("roughnessFactor", .23)
        self.assertEqual(e.row()["roughness"], .23)
        e.role_reset.click()
        self.assertEqual(self.cfg["material_edits"]["0"], {"roughnessFactor": .23})
        e.restore()
        self.assertEqual(self.cfg, self.initial)

    def test_gta_surface_binding_respects_active_shader_family(self):
        from preview_renderer import active_surface
        from material_edits import preview_only
        material = {"_gtaSurface": {"map": {"index": 1}, "intensity": 2.}}
        self.assertEqual(active_surface(material, {"role": "metal"}), material["_gtaSurface"])
        for role in ("light", "glass"):
            self.assertFalse(active_surface(material, {"role": role}))
        self.assertEqual(preview_only(material, {"alphaMode": "BLEND"}, "rubber"), ["alphaMode"])
        self.assertEqual(preview_only(material, {"alphaMode": "OPAQUE"}, "glass"), ["alphaMode"])

    def test_select_imported_palette_without_reassigning_local_colour_or_chrome(self):
        from gta5_paint import PALETTE
        e, ui = self.e, self.ui
        original = {"materials": [{"name": str(i), "extras": {"resolvedPaint": {"channel": channel}}}
                                  for i, channel in enumerate((0, 0, 1, 2, 3))],
                    "extras": {"colorVariations": [{"indices": [1, 2, 3, 4]}, {"indices": [11, 12, 13, 120]}]}}
        self.cfg["material_overrides"] = {}
        ui.doc = ui.view.doc = e.open(original, ui.p, "source.glb", b"")
        ui.view.rows = plan(ui.doc)
        ui.material_items = []
        e.show(0)
        self.assertFalse(e.variation.isHidden())
        e.change("baseColorFactor", [.4, .3, .2, 1])
        e.variation.activated.emit(2)
        self.assertEqual(e.row()["linear"], [.4, .3, .2, 1])
        for i in (1, 2, 3):
            self.assertEqual(ui.view.rows[i]["linear"][:3], [linear(v) for v in bytes.fromhex(PALETTE[10+i])])
        self.assertNotIn("3", self.cfg["paint_channels"])
        ui.view.history(False)
        self.assertNotIn("paint_channels", self.cfg)
        ui.view.history(True)
        self.assertEqual(plan(apply(original, self.cfg)), ui.view.rows)

    def test_paint_channels_and_local_colour_override(self):
        e, ui = self.e, self.ui
        original = {"materials": [{"name": str(i), "extras": {"resolvedPaint": {"channel": channel}}}
                                  for i, channel in enumerate((0, 0, 1, 2))]}
        cfg = self.cfg
        cfg["material_overrides"] = {}
        ui.doc = ui.view.doc = e.open(original, ui.p, "source.glb", b"")
        ui.view.rows = plan(ui.doc)
        ui.material_items = []
        e.show(0)
        self.assertIn("Primary", e.controls["paint"].title.text())
        e.change("paint", [.1, .2, .35])
        self.assertEqual(ui.view.rows[1]["linear"], [.1, .2, .35, 1.])
        self.assertEqual(ui.view.rows[2]["linear"], [1]*4)
        e.change("baseColorFactor", [.7, .3, .1, .9])
        self.assertEqual(ui.view.rows[1]["linear"], [.1, .2, .35, 1.])
        e.show(2)
        self.assertIn("Secondary", e.controls["paint"].title.text())
        e.show(3)
        self.assertIn("channel 2", e.controls["paint"].title.text())

    def _with_liveries(self):
        doc = deepcopy(self.source)
        first = len(doc.setdefault("textures", []))
        for i in range(2):
            image = self.root / f"graphics{i}.png"
            Image.new("RGBA", (16, 8), (230, i * 120, 45, 98)).save(image)
            doc.setdefault("images", []).append({"uri": imported_texture(image)})
            doc["textures"].append({"source": len(doc["images"]) - 1})
        mat = doc["materials"][0]
        mat["extras"] = dict(resolvedPaint={"channel": 0}, liveries=[
            dict(name=label, index=first+i, texCoord=1, sourceOrdinal=i+1)
            for i, label in enumerate(("Orange", "Gold"))])
        doc["extras"] = dict(defaultLivery=2, colorVariations=[
            dict(indices=[1], liveries=["false", "true"]), dict(indices=[11], liveries=["true", "false"])])
        self.ui.doc = self.ui.view.doc = self.e.open(doc, self.ui.p, "source.glb", self.ui.data)
        self.ui.view.rows = plan(self.ui.doc)
        self.e.show(0)
        return doc

    def test_select_printed_graphics_without_changing_original_or_other_settings(self):
        from material_editor import properties, state
        from source_livery import PrintImage
        ui, e = self.ui, self.e
        self.assertTrue(ui.livery_choice.isHidden())
        doc = self._with_liveries()
        original = deepcopy(doc)
        picker = e.liveries
        while picker.future:
            picker.future.result(timeout=3)
            picker.complete()
        self.assertNotIn("livery", self.cfg)
        self.assertEqual(e.material()["_liveryChoice"], 2)
        for combo in picker.menus:
            self.assertTrue(all(not combo.itemIcon(i).isNull() for i in (0, 2, 3)))
            self.assertTrue(combo.itemIcon(1).isNull())
            self.assertEqual(combo.currentIndex(), 0)
        with patch.object(ui.view, "material_changed", wraps=ui.view.material_changed) as redraw:
            ui.livery_choice.activated.emit(2)
            self.assertTrue(redraw.call_args.kwargs["texture"])
            self.assertEqual(picker.menus[1].currentData(), 1)
            self.assertEqual(e.material()["_liveryChoice"], 1)
            e.change("baseColorFactor", [.1, .2, .3, 1.])
            self.assertTrue(redraw.call_args.kwargs["texture"])
            self.assertEqual(properties(e.material(), e.row(), e.edit())["baseColorFactor"], [.1, .2, .3, 1.])
            self.assertEqual(e.material()["pbrMetallicRoughness"]["baseColorFactor"], [1., 1., 1., 1.])
        for i, texture in enumerate(ui.doc["textures"]):
            if isinstance(ui.doc["images"][texture["source"]], PrintImage):
                self.assertEqual(e.textures.assign.findData(i), -1)
        picker.menus[1].activated.emit(1)
        self.assertEqual(self.cfg["livery"], 0)
        self.assertNotIn("_liveryPaint", e.material())
        self.assertEqual(e.row()["linear"], [.1, .2, .3, 1.])
        ui.view.history(False)
        self.assertEqual(self.cfg["livery"], 1)
        ui.view.history(True)
        self.assertEqual(self.cfg["livery"], 0)
        e.set_source_preview(True)
        self.assertFalse(ui.livery_choice.isEnabled())
        self.assertEqual(e.material()["_liveryChoice"], 2)
        e.set_source_preview(False)
        self.assertEqual(ui.livery_choice.currentData(), 0)
        saved = json.loads(json.dumps(self.cfg))
        self.assertEqual(state(saved)["livery"], 0)
        self.assertNotIn("_liveryPaint", apply(doc, saved)["materials"][0])
        ui.livery_choice.activated.emit(0)
        self.assertNotIn("livery", self.cfg)
        self.assertEqual(e.material()["_liveryPaint"], [.1, .2, .3, 1.])
        self.assertEqual(doc, original)
        self.assertEqual(ui.view.rows, plan(apply(doc, self.cfg)))

    def test_linked_kit_refreshes_active_assignments_using_original_indices(self):
        e, ui = self.e, self.ui
        doc = self._with_liveries()
        doc["extras"]["liveryLinks"] = {"baseMaterials": len(doc["materials"])}
        mesh = next(mesh for mesh in doc["meshes"] if any(p.get("material") == 0 for p in mesh["primitives"]))
        parts = mesh["primitives"]
        original = next(p for p in parts if p.get("material") == 0)
        size = len(parts)
        for number in [1, 2]:
            parts.append(dict(original, extras={"gta5LiveryChoices": [number]}))
        count = e.surfaces.count()
        with patch.object(ui, "preview") as preview:
            ui.livery_choice.activated.emit(2)
            preview.assert_called_once_with(sync=False)
            self.assertEqual(e.surfaces.count(), count + 1)
            ui.livery_choice.activated.emit(3)
            self.assertEqual(e.surfaces.count(), count + 1)
            ids = [e.surfaces.item(i).data(Qt.UserRole) for i in range(e.surfaces.count())]
            i = doc["meshes"].index(mesh)
            self.assertIn([i, size + 1], ids)
            self.assertNotIn([i, size], ids)
            ui.livery_choice.activated.emit(1)
            self.assertEqual(e.surfaces.count(), count)

    def test_legacy_and_incomplete_source_graphics_are_explained(self):
        picker = self.e.liveries
        doc = deepcopy(self.source)
        doc["materials"][0]["extras"] = dict(sourceShader="vehicle_paint3",
                                               samplers={"hash_0ad3a268": "design"})
        project = dict(gta5={"sourceModel": "source"}, config={})
        picker.open(doc, project, None)
        self.assertFalse(picker.hint.isHidden())
        self.assertIn("Refresh GTA V textures", picker.hint.text())
        doc["extras"] = {"liveryWarnings": ["Missing linked source fragment."]}
        picker.open(doc, project, None)
        self.assertIn("Missing linked source fragment.", picker.hint.text())
        picker.open(self.source, self.ui.p, None)
        self.assertTrue(picker.hint.isHidden())

    def test_livery_auto_follows_matching_paint_and_project_change_drops_icons(self):
        ui, e = self.ui, self.e
        self._with_liveries()
        ui.paint_choice.activated.emit(2)
        self.assertEqual(e.material()["_liveryChoice"], 1)
        self.assertEqual(ui.livery_choice.currentIndex(), 0)
        self.assertIn("1 of 2", ui.livery_choice.currentText())
        ui.livery_choice.activated.emit(3)
        ui.paint_choice.activated.emit(1)
        ui.paint_choice.activated.emit(2)
        self.assertEqual(e.material()["_liveryChoice"], 2)
        self.assertTrue(ui.open(main.ROOT / "examples/kiri86/kiri86.vehicle", confirmed=True))
        self.assertFalse(e.liveries.future)
        self.assertFalse(e.liveries.timer.isActive())
        self.assertTrue(ui.livery_choice.isHidden())
        self.assertFalse(ui.livery_choice.count())

    def test_compiled_report_uses_actual_lod_binding_and_build_receipt(self):
        rows = self.ui.view.rows
        folder = self.root / "resources"
        folder.mkdir()
        report = folder / "conversion-report.json"
        report.write_text(json.dumps({"decisions": [{"classification": row} for row in rows], "tiers": {
            "Base": {"levels": {"1": [{"sourceMaterial": 0, "decision": 1}]},
                     "materials": [{"shader": "412da645"}, {"shader": "476ac73a"}]}}}))
        config = self.root / "config.json"
        config.write_text(json.dumps(self.cfg))
        receipt = {"outputs": {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in (config, report)}}
        (self.root / "build-inputs.json").write_text(json.dumps(receipt))
        self.assertEqual(compiled_report(report, self.cfg, rows)[0], "Base LOD 1 · 476ac73a")
        report.write_text("{}")
        with self.assertRaisesRegex(ValueError, "changed"):
            compiled_report(report, self.cfg, rows)

    def test_numeric_fields_do_not_overlap_sliders_or_restore_controls(self):
        from material_controls import Numeric
        for width in (256, 303, 400):
            amount = Numeric("Roughness")
            self.addCleanup(amount.deleteLater)
            amount.setAttribute(Qt.WA_DontShowOnScreen)
            amount.resize(width, 70)
            amount.show()
            amount.layout().activate()
            self.assertGreater(amount.field.width(), 65)
            self.assertLess(amount.slider.geometry().right(), amount.field.geometry().left())
            self.assertLess(amount.field.geometry().right(), amount.reset.geometry().left())
            self.assertLess(amount.reset.geometry().right(), width)

    def test_texture_panel_reuses_embedded_and_source_images(self):
        e = self.e
        path = self.root / "sample.jpg"
        Image.new("RGB", (4, 4), (0, 130, 60)).save(path)
        panel = e.textures
        panel.select()
        panel.slot.setCurrentIndex(panel.slot.findData("baseColorTexture"))
        with patch("material_textures.read_task", lambda owner, title, action: action()):
            panel.load_file(path)
        panel.select()
        index = panel.index
        self.assertGreaterEqual(index, len(self.source.get("textures", [])))
        panel.future.result(timeout=3)
        panel.complete()
        self.assertIn("JPEG", panel.caption.text())
        self.assertFalse(panel.preview.icon().isNull())
        panel.slot.setCurrentIndex(panel.slot.findData("normalTexture"))
        panel.select()
        panel.reassign(panel.assign.findData(index))
        self.assertEqual(references(e.material())["normalTexture"], index)
        self.assertEqual(references(e.material())["baseColorTexture"], index)
        panel.select()
        panel.remove.click()
        self.assertNotIn("normalTexture", references(e.material()))
        panel.select()
        self.assertTrue(panel.restore.isEnabled())
        panel.restore.click()
        self.assertEqual(references(e.material()).get("normalTexture"), references(self.source["materials"][0]).get("normalTexture"))
        if self.source.get("textures"):
            panel.select()
            panel.reassign(panel.assign.findData(0))
            self.assertEqual(references(e.material())["normalTexture"], 0)
        self.assertEqual(self.source, e.original)

    def test_gta_surface_priority_and_source_provenance(self):
        ui, e = self.ui, self.e
        doc = deepcopy(self.source)
        material = doc["materials"][0]
        material["extras"] = {"sourceShader": "vehicle_mesh"}
        material["_gtaSurface"] = {"intensity": .5, "map": {"index": 0}}
        ui.doc = ui.view.doc = e.open(doc, ui.p, "source.glb", b"")
        ui.view.rows = plan(ui.doc, self.cfg["material_overrides"])
        e.show(0)
        self.assertIn("vehicle_mesh", e.identity.text())
        e.controls["specularFactor"].field.setValue(2.5)
        self.assertEqual(e.material()["_gtaSurface"]["intensity"], 2.5)
        e.change("roughnessFactor", .3)
        self.assertIn("roughnessFactor", e.diagnostic.text())
        e.texture("specularTexture", None)
        self.assertNotIn("roughnessFactor", e.diagnostic.text())
        self.assertEqual(doc["materials"][0]["_gtaSurface"]["intensity"], .5)
