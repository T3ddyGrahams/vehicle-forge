"""Shared material and texture inspection. All Qt windows stay off-screen."""
from concurrent.futures import Future
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from material_controls import menu
from material_editor import compiled_report, describe_materials
from material_slots import catalog, references
from material_textures import Inspector, imported_texture, qimage
from project_sections import Page
import test_material_editor as fixtures


def slots(material, edit=None, role="paint"):
    return {s.key: s for s in catalog(material, edit or {}, role)}


class TextureEvidence(unittest.TestCase):
    def test_packed_channels_and_per_map_uv_are_read_only_views(self):
        material = dict(alphaMode="MASK",
                        pbrMetallicRoughness=dict(baseColorTexture=dict(index=4, texCoord=2),
                            metallicRoughnessTexture=dict(index=3, texCoord=0, extensions={
                                "KHR_texture_transform":dict(texCoord=1, scale=[2,3], offset=[.25,.25])})),
                        extensions={"KHR_materials_specular":dict(specularColorTexture=dict(index=7)),
                                    "KHR_materials_clearcoat":dict(clearcoatNormalTexture=dict(index=2))})
        original = deepcopy(material)
        info = slots(material)
        packed = info["metallicRoughnessTexture"]
        self.assertEqual(packed.channel,"G")
        metal = info["metallicChannel"]
        self.assertEqual((metal.owner, metal.channel, metal.image), (packed.key,"B",3))
        self.assertFalse(metal.editable)
        self.assertEqual(metal.uv, "UV1 · tile 2 × 3 · offset 0.25, 0.25")
        self.assertIn("UV1\ntile 2 × 3\noffset 0.25, 0.25", metal.details)
        self.assertIn("Green    Roughness", metal.details)
        self.assertIn("Blue    Metallic", metal.details)
        self.assertNotIn(" · ", metal.details)
        self.assertEqual(info["alphaChannel"].uv, "UV2")
        self.assertEqual(info["alphaChannel"].channel, "A")
        self.assertFalse(info["source.clearcoatNormalTexture"].editable)
        self.assertFalse(info["source.specularColorTexture"].editable)
        self.assertEqual(info["baseColorTexture"].origin,"Imported")
        self.assertEqual(material, original)

    def test_details_preserve_authored_texture_names_and_hide_dictionary_directories(self):
        tex = "Artist · Night"
        material = dict(extras=dict(samplers={"diffusesampler": tex}, samplerBindings={
            "diffusesampler": dict(status="missing", dictionary=r"C:\private\shared.ytd")}))
        slot = slots(material)["baseColorTexture"]
        self.assertIn(tex, slot.details)
        self.assertIn("shared.ytd", slot.details)
        self.assertIn("Missing", slot.details)
        self.assertNotIn("private", slot.details)

    def test_assignable_maps_follow_material_and_preserve_explicit_removals(self):
        paint = slots({})
        self.assertIn("clearcoatTexture",paint)
        self.assertNotIn("emissiveTexture",paint)
        self.assertNotIn("opacityTexture",paint)
        lamp = slots({},role="light")
        self.assertIn("emissiveTexture",lamp)
        self.assertNotIn("clearcoatTexture",lamp)
        self.assertNotIn("specularTexture",lamp)
        self.assertIn("opacityTexture",slots({},role="glass"))
        edit = {"textures":{"emissiveTexture":None}}
        self.assertEqual(slots({},edit)["emissiveTexture"].origin,"Removed")
        m = {"normalTexture":{"index":2}}
        self.assertEqual(slots(m,{"textures":{"normalTexture":2}})["normalTexture"].origin,"Manual")

    def test_missing_ambiguous_retained_and_approximated_source_are_distinct(self):
        meta = dict(samplers={"diffusesampler":"a","specsampler":"b","detailsampler":"c"},
                    samplerBindings={
                        "diffusesampler":{"status":"missing","approximation":"Constant swatch"},
                        "specsampler":{"status":"missing"}, "bumpsampler":{"status":"ambiguous"},
                        "detailsampler":{"status":"retained","textureIndex":7,"reason":"No direct target"}})
        m = {"extras":meta}
        info = slots(m)
        self.assertEqual(info["baseColorTexture"].origin,"Fallback")
        self.assertIn("Missing",info["baseColorTexture"].note)
        self.assertEqual(info["specularTexture"].origin,"Missing")
        self.assertEqual(info["normalTexture"].origin,"Ambiguous")
        retained = info["source.detailsampler"]
        self.assertEqual((retained.image,retained.editable),(7,False))
        self.assertIn("No direct target",retained.note)
        meta["samplerBindings"]["detailsampler"].update(target="normalTexture")
        m["normalTexture"] = dict(index=7)
        info = slots(m)
        self.assertNotIn("source.detailsampler",info)
        self.assertEqual(info["normalTexture"].title,"Detail normal")

    def test_linear_mask_cannot_be_confused_with_an_editable_color_map(self):
        m = {"extras":{"specularTexture":{"index":7}, "samplerBindings":{
                 "specsampler":{"textureIndex":7,"status":"retained"}}}}
        info = slots(m)
        self.assertEqual(info["source.specsampler"].image,7)
        self.assertFalse(info["source.specsampler"].editable)
        self.assertIsNone(info["specularTexture"].image)
        m["_gtaSurface"] = dict(map=dict(index=7),mask=[0,1,0])
        info = slots(m)
        self.assertNotIn("source.specsampler",info)
        self.assertIn("RGB weights 0, 1, 0",info["specularTexture"].info)
        self.assertNotIn("metallicRoughnessTexture",info)

    def test_rgb_alpha_and_linear_channel_views_do_not_mutate_source(self):
        pixels=Image.new("RGBA",(11,7),(27,65,152,91))
        self.assertEqual(qimage(pixels,"RGB").pixelColor(0,0).getRgb(), (27,65,152,255))
        self.assertEqual(qimage(pixels,"A").pixelColor(0,0).getRgb(), (91,91,91,255))
        self.assertEqual(pixels.getpixel((0,0)),(27,65,152,91))


class MaterialPanel(unittest.TestCase):
    """Reuse the existing local Kiri fixture and original source snapshots."""
    setUp = fixtures.MaterialEditorTests.setUp
    _with_liveries = fixtures.MaterialEditorTests._with_liveries

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def image(self, value=(17,64,127,254)):
        path=self.root/"assign.png"
        Image.new("RGBA",(17,9),value).save(path)
        return imported_texture(path)

    def drain(self):
        p = self.e.textures
        while p.future:
            try:
                p.future.result(timeout=3)
            except (OSError,ValueError):
                pass
            p.complete()

    def test_active_tabs_preserve_category_and_scope_is_explicit(self):
        e,ui=self.e,self.ui
        e.tabs.buttons[3].click()
        self.assertEqual(e.category.currentData(),"textures")
        self.assertFalse(e.sections["textures"].isHidden())
        self.assertTrue(e.category.isHidden())
        self.assertGreater(e.surfaces.count(),1)
        e.scope_tabs.buttons[1].click()
        self.assertFalse(e.assignments_box.isHidden())
        self.assertFalse(e.sections["textures"].isEnabled())
        self.assertTrue(e.sections["textures"].isHidden())
        self.assertTrue(e.conversion.isHidden())
        self.assertEqual(self.cfg,self.initial)
        e.surfaces.item(0).setSelected(True)
        self.assertTrue(e.copy.isEnabled())
        e.copy.click()
        self.assertEqual(len(self.cfg["material_copies"]),1)
        self.assertTrue(e.assignments_box.isHidden())
        self.assertTrue(e.sections["textures"].isEnabled())
        self.assertFalse(e.sections["textures"].isHidden())
        self.assertFalse(e.conversion.isHidden())
        self.assertEqual(e.category.currentData(),"textures")
        ui.view.history(False)
        self.assertEqual(self.cfg,self.initial)
        self.assertEqual(e.original,self.source)

    def test_readable_material_choices_keep_search_and_slot_identity(self):
        combo = menu("Material", searchable=True)
        combo.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(combo.deleteLater)
        rows = [dict(name="Custom rim", role="metal"), dict(name="shader_x paint_a", role="paint"),
                dict(name="shader_x paint_b", role="paint")]
        materials = [dict(extras=dict(sourceShader="shader_x", sourceShaderIndex=i)) for i in range(len(rows))]
        combo.addItems([row["name"] for row in rows])
        describe_materials(combo, rows, materials)
        self.assertEqual(combo.itemText(0), "Custom rim")
        self.assertNotEqual(combo.itemText(1), combo.itemText(2))
        self.assertNotIn("shader_x", combo.itemText(2))
        self.assertIn("shader_x paint_b", combo.itemData(2, Qt.ToolTipRole))
        finder = combo.completer()
        finder.setCompletionPrefix("PAINT_B")
        self.assertEqual(finder.completionCount(), 1)
        match = finder.completionModel().index(0, 0)
        self.assertEqual(match.data(), combo.itemText(2))
        finder.activated[QModelIndex].emit(match)
        self.assertEqual(combo.currentIndex(), 2)
        self.assertEqual(combo.currentText(), combo.itemText(2))
        self.assertEqual(rows[2]["name"], "shader_x paint_b")

    def test_shader_hash_is_searchable_without_being_an_option_title(self):
        combo = self.ui.override
        i = combo.findData("glass")
        code = combo.itemData(i, Qt.ToolTipRole)
        self.assertNotIn(code, combo.itemText(i))
        finder = combo.completer()
        finder.setCompletionPrefix(code)
        self.assertEqual(finder.completionCount(), 1)
        self.assertEqual(finder.completionModel().index(0, 0).data(Qt.UserRole), "glass")
        self.assertEqual(self.cfg, self.initial)

    def test_viewport_selection_and_mesh_isolation(self):
        e,ui=self.e,self.ui
        i=e.index
        e.isolate.click()
        self.assertEqual(ui.view.selection,{("material",i)})
        self.assertTrue(ui.view.hidden)
        self.assertFalse(any(mesh in ui.view.hidden for mesh,slot,*_ in ui.view.parts if slot==i))
        e.show_all.click()
        self.assertFalse(ui.view.hidden)
        self.assertEqual(self.cfg,self.initial)

    def test_explicit_native_paint_survives_copy_until_unlinked(self):
        e=self.e
        e.bind_paint(1)
        e.surfaces.item(0).setSelected(True)
        e.duplicate()
        original=self.cfg["body_paint"]["0"]
        copy=self.cfg["body_paint"][str(e.index)]
        self.assertEqual(copy["channel"],original["channel"])
        self.assertEqual(copy["name"],e.row()["name"])
        self.assertNotEqual(copy["name"],original["name"])
        e.bind_paint(0)
        self.assertEqual(self.cfg["body_paint"],{"0":original})
        self.ui.view.history(False)
        self.assertEqual(self.cfg["body_paint"][str(e.index)],copy)
        self.assertEqual(e.original,self.source)

    def test_source_geometry_and_undo_survive_deferred_drag_and_escape(self):
        ui,e=self.ui,self.e
        slider=e.controls["roughnessFactor"].slider
        count=len(ui.edits)
        with patch.object(ui.view,"material_changed",wraps=ui.view.material_changed) as update:
            slider.setSliderDown(True)
            for position in range(510,600):
                slider.setValue(position)
            self.assertEqual(update.call_count,0)
            e.flush_change()
            self.assertEqual(update.call_count,1)
            self.assertAlmostEqual(e.row()["roughness"],.599)
            slider.setValue(701)
            slider.setSliderDown(False)
            self.assertEqual(update.call_count,2)
            self.assertFalse(any(c.kwargs["texture"] or c.kwargs["assignment"] for c in update.call_args_list))
        self.assertEqual(len(ui.edits),count+1)
        self.assertAlmostEqual(e.row()["roughness"],.701)
        before=deepcopy(self.cfg)
        slider.setSliderDown(True)
        slider.setValue(348)
        e.flush_change()
        slider.setValue(811)
        QTest.keyClick(slider,Qt.Key_Escape)
        self.assertFalse(e.gesture_timer.isActive())
        self.assertIsNone(e.pending)
        self.assertEqual(self.cfg,before)
        self.assertEqual(len(ui.edits),count+1)
        ui.view.history(False)
        self.assertEqual(self.cfg,self.initial)
        self.assertEqual(e.original,self.source)

    def test_opacity_restores_only_alpha_and_retains_authored_rgb(self):
        e=self.e
        control=e.controls["baseColorFactor"]
        before=control.values
        alpha=before[3]
        e.change("baseColorFactor",[.1,.2,.3,.2])
        control.opacity.reset.click()
        self.assertEqual(e.edit()["baseColorFactor"],[.1,.2,.3,alpha])
        self.ui.view.history(False)
        self.assertEqual(e.edit()["baseColorFactor"],[.1,.2,.3,.2])
        self.assertEqual(e.original,self.source)

    def test_hex_input_preserves_precision_unless_explicitly_changed_and_never_tints_alpha(self):
        from gta5_paint import linear
        e=self.e
        authored = [.123456789, .223456789, .323456789, .378]
        e.change("baseColorFactor",authored)
        control=e.controls["baseColorFactor"]
        before=len(self.ui.edits)
        control.hex.editingFinished.emit()
        self.assertEqual(e.edit()["baseColorFactor"],authored)
        control.hex.setText("zzzzzz")
        control.hex.editingFinished.emit()
        self.assertFalse(control.invalid.isHidden())
        self.assertEqual(len(self.ui.edits),before)
        control.hex.setText("#36B100")
        control.hex.editingFinished.emit()
        self.assertEqual(e.edit()["baseColorFactor"],[linear(54),linear(177),linear(0),.378])
        self.assertIn("#36B100",control.swatch.toolTip())
        self.assertTrue(control.invalid.isHidden())
        self.assertEqual(len(self.ui.edits),before+1)
        self.ui.view.history(False)
        self.assertEqual(e.edit()["baseColorFactor"],authored)
        self.assertEqual(e.original,self.source)

    def test_missing_map_is_distinct_from_an_empty_slot_and_click_chooses_a_file(self):
        e = self.e
        p = e.textures
        source = {"extras": {"samplers": {"diffusesampler": "original"},
                             "samplerBindings": {"diffusesampler": {"status": "missing"}}}}
        with patch.object(e, "material", return_value=source):
            p.select()
            p.cards["baseColorTexture"].click()
            self.assertEqual(p.caption.text(), "Source image missing")
            self.assertNotIn("inspect", p.preview.toolTip())
            with patch.object(p, "choose") as choose:
                p.preview.click()
                choose.assert_called_once_with()
            p.cards["normalTexture"].click()
            self.assertEqual(p.caption.text(), "No map assigned")
            self.assertTrue(p.note.isHidden())
        e.texture("baseColorTexture", self.image())
        p.select()
        p.cards["baseColorTexture"].click()
        self.assertIn("inspect", p.preview.toolTip())
        self.drain()

    def test_one_decode_per_shared_image_no_silent_write_through_channel(self):
        import material_textures
        e=self.e
        image=self.image()
        for key in ("baseColorTexture","normalTexture","metallicRoughnessTexture"):
            e.texture(key,image)
        panel=e.textures
        with patch("material_textures.image_request",wraps=material_textures.image_request) as request:
            panel.select()
            self.drain()
            panel.cards["metallicChannel"].click()
            self.drain()
            indices=[c.args[3] for c in request.call_args_list]
            self.assertEqual(len(indices),len(set(indices)))
        self.assertEqual(panel.slot.currentData(),"metallicChannel")
        self.assertTrue(panel.remove.isHidden())
        self.assertFalse(panel.preview.acceptDrops())
        before=deepcopy(self.cfg)
        panel.write(value=None)
        self.assertEqual(self.cfg,before)
        panel.owner_link.click()
        self.assertEqual(panel.slot.currentData(),"metallicRoughnessTexture")
        self.assertTrue(panel.preview.acceptDrops())
        self.assertIn("packed",panel.note.text())
        panel.remove.click()
        self.assertNotIn("metallicRoughnessTexture",references(e.material()))
        self.assertIn("normalTexture",references(e.material()))
        self.assertEqual(e.original,self.source)

    def test_reused_indices_do_not_leak_a_previous_thumbnail(self):
        e=self.e
        p=e.textures
        e.texture("baseColorTexture",self.image())
        stale=Future()
        stale.set_running_or_notify_cancel()
        with patch("material_textures.image_request",return_value=stale):
            p.select()
            self.assertIs(p.future,stale)
        first=p.index
        e.texture("baseColorTexture",self.image((51,77,122,255)))
        p.select()
        self.assertEqual(p.index,first)
        stale.set_result((Image.new("RGBA",(1,1),"red"),"stale"))
        self.drain()
        self.assertNotIn("stale",p.caption.text())
        self.assertEqual(p.images[p.index][0].getpixel((0,0)),(51,77,122,255))
        e.texture("baseColorTexture",self.image((0,99,51,255)))
        p.select()
        self.drain()
        self.assertEqual(p.images[p.index][0].getpixel((0,0)),(0,99,51,255))
        self.assertEqual(e.original,self.source)

    def test_print_opacity_is_uniform_but_rgb_rebuilds_composite(self):
        e = self.e
        original = deepcopy(self._with_liveries())
        paint = e.material()["_liveryPaint"]
        with patch.object(self.ui.view, "material_changed", wraps=self.ui.view.material_changed) as refresh:
            e.change("baseColorFactor", [*paint[:3], .37])
            self.assertFalse(refresh.call_args.kwargs["texture"])
            self.assertAlmostEqual(e.row()["linear"][3], .37)
            e.change("baseColorFactor", [.2, .35, .85, .37])
            self.assertTrue(refresh.call_args.kwargs["texture"])
        self.assertEqual(e.original, original)

    def test_texture_selection_change_during_read_discards_file(self):
        e = self.e
        p = e.textures
        p.select()
        p.activate("baseColorTexture")
        self.image()

        def selected_another(_, label, read):
            payload = read()
            e.show(1)
            return payload

        with patch("material_textures.read_task", selected_another):
            p.load_file(self.root / "assign.png")
        self.assertEqual(self.cfg, self.initial)
        self.assertIn("Selection changed", p.caption.text())
        p.stop()

    def test_generated_print_and_original_print_are_separate(self):
        e=self.e
        original=deepcopy(self._with_liveries())
        p=e.textures
        p.select()
        self.drain()
        p.cards["print"].click()
        self.assertEqual(p.cards["print"].slot.origin,"Generated")
        self.assertIn("Generated",p.caption.text())
        self.assertFalse(p.preview.acceptDrops())
        self.assertEqual(p.assign.findData(p.index),-1)
        ink=p.cards["ink"].slot
        self.assertEqual((ink.origin,ink.uv,ink.channel),("Imported","UV1","A"))
        self.assertEqual(p.images[ink.image][0].getpixel((0,0))[3],98)
        self.assertNotEqual(ink.image,p.index)
        self.assertFalse(ink.editable)
        with patch("material_textures.read_task",lambda parent,title,task:task()), \
             patch.object(QDialog,"exec",lambda dialog: self.assertEqual(dialog.pixels.size,(16,8))):
            p.preview.click()
            e.liveries.graphic.click()
        self.assertEqual(e.original,original)

    def test_pack_click_during_loading_keeps_worker_and_missing_source_is_reported(self):
        p=self.e.textures
        future=Future()
        future.set_running_or_notify_cancel()
        with patch("material_textures.image_request",return_value=future) as request:
            p.select()
            p.cards["metallicChannel"].click()
            self.assertEqual(request.call_count,1)
            self.assertIs(p.future,future)
        future.set_exception(FileNotFoundError())
        self.drain()
        self.assertEqual(p.cards["metallicChannel"].status.text(),"Missing")
        self.assertIn("Missing source file",p.caption.text())
        self.assertEqual(self.cfg,self.initial)

    def test_reliable_texture_origin_requires_a_verified_receipt(self):
        report_dir=self.root/"resources"
        report_dir.mkdir()
        report=report_dir/"conversion-report.json"
        config=self.root/"config.json"
        config.write_text(json.dumps(self.cfg))
        sections=[dict(sourceMaterial=0,decision=0)]*2
        material=dict(shader="12345678",generatedTextures={"g":"paint"},inheritedTextures={"d":"source"},
                      neutralAuxiliary={"n":"neutral"})
        report.write_text(json.dumps(dict(decisions=[dict(classification=r) for r in self.ui.view.rows],
                          samplerRoles={"g":"diffuse"},tiers={"Base":dict(levels={"2":sections},materials=[material])})))
        receipt=dict(outputs={f.relative_to(self.root).as_posix():hashlib.sha256(f.read_bytes()).hexdigest()
                              for f in (config,report)})
        (self.root/"build-inputs.json").write_text(json.dumps(receipt))
        text=compiled_report(report,self.cfg,self.ui.view.rows)[0]
        self.assertEqual(text.count("Generated · diffuse · paint"),1)
        self.assertIn("Donor · d · source",text)
        self.assertIn("Neutral fallback · n · neutral",text)
        report.write_text("{}")
        with self.assertRaises(ValueError):
            compiled_report(report,self.cfg,self.ui.view.rows)

    def test_channel_inspector_visible_tabs_and_exact_pixels(self):
        image=Image.new("RGBA",(17,11),(4,84,255,41))
        dialog=Inspector(self.e.panel,image,"Image","Texture",channel="G")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.pixmap.toImage().pixelColor(0,0).red(),84)
        fitted = dialog.surface.size()
        self.assertEqual(fitted, dialog.pixmap.size().scaled(dialog.area.viewport().size(), Qt.KeepAspectRatio))
        dialog.tabs.buttons[5].click()
        self.assertEqual(dialog.surface.size(), fitted)
        dialog.resize(640, 380)
        self.app.processEvents()
        self.assertNotEqual(dialog.surface.size(), fitted)
        self.assertEqual(dialog.surface.size(),
                         dialog.pixmap.size().scaled(dialog.area.viewport().size(), Qt.KeepAspectRatio))
        dialog.fit.setChecked(False)
        self.assertEqual(dialog.pixmap.toImage().pixelColor(0,0).red(),41)
        self.assertEqual(dialog.surface.size(),dialog.pixmap.size())

    def test_no_horizontal_overflow_or_covered_thumbnail_labels(self):
        ui,e=self.ui,self.e
        ui.backup.stop()
        ui.resize(1366,768)
        ui.show()
        ui.navigate(Page.MATERIALS)
        frame=ui.page_widgets["Materials"]
        frame.setFixedWidth(344)
        for key in e.sections:
            e.set_category(key)
            for _ in range(4):
                self.app.processEvents()
            self.assertEqual(frame.horizontalScrollBar().maximum(),0,key)
            if key == "shader":
                self.assertLess(e.shader_title.geometry().right(), ui.override.x())
                self.assertGreaterEqual(e.shader_title.width(), e.shader_title.fontMetrics().horizontalAdvance("Shader"))
                self.assertFalse(e.identity.isVisible())
        e.set_category("textures")
        self.app.processEvents()
        p=e.textures
        for button in p.cards.values():
            self.assertTrue(button.rect().contains(button.picture.geometry()))
            self.assertGreaterEqual(button.caption.height(),button.caption.fontMetrics().height())
            self.assertFalse(button.picture.geometry().intersects(button.caption.geometry()))
            self.assertTrue(button.toolTip())
        self.assertLess(p.preview.geometry().right(),p.heading.x())
        e.set_category("surface")
        self.app.processEvents()
        for control in e.controls.values():
            if control.isVisible() and hasattr(control,"number") and not control.title.isHidden():
                self.assertLess(control.title.geometry().right(),control.number.x())
        ui.hide()
