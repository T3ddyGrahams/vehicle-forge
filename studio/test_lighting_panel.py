import json
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from main import Studio
from light_assignments import resolve


class LightingPanelTests(unittest.TestCase):
    def test_combined_turn_filter_never_includes_center_or_excluded_island(self):
        import numpy as np
        from types import SimpleNamespace
        from lighting_panel import LightingPanel
        app=QApplication.instance() or QApplication([])
        doc={"nodes":[dict(name="Housing")],"materials":[dict(name="Bulb")]}
        lamps={"0:0:0":dict(role="brake",material=0,yaw=180,side="left",combinedTurn=True),
               "0:0:3":dict(role="brake",material=0,yaw=180,side="center"),
               "0:0:6":dict(role="indicator",material=0,yaw=180,side="right",rearTone="amber")}
        regions={k:list(range(i*3,i*3+3)) for i,k in enumerate(lamps)}
        view=SimpleNamespace(rows=[],part_keys=[(0,0)],parts=[(None,np.arange(9))],update=lambda:None)
        host=SimpleNamespace(doc=doc,p={"config":{},"source":"example.glb"},data=b"",view=view,
                             lighting_dialog=lambda:None)
        panel=LightingPanel(host)
        with patch("lighting_panel.resolve_auto",return_value=(lamps,regions,set(),{})), \
             patch("lighting_panel.primitives",return_value=[((0,0),dict(material=0))]), \
             patch("lighting_panel.fingerprint",return_value="source"), \
             patch("lighting_panel.triangles",return_value=np.arange(9).reshape(-1,3)):
            panel.refresh(True)
            panel.functions.setCurrentIndex(panel.functions.findData("rear"))
            panel.preview.setChecked(True)
            self.assertEqual(panel.functions_for("0:0:0"),{"brake","rear"})
            self.assertEqual(panel.functions_for("0:0:3"),{"brake"})
            self.assertTrue(panel.tree_items["0:0:3"].isHidden())
            self.assertIn("combined",panel.tree_items["0:0:0"].text(1))
            self.assertIn("amber",panel.tree_items["0:0:6"].text(1))
            self.assertTrue(panel.functions.currentText().endswith("1"))
            self.assertEqual([o.indices.tolist() for o in panel.overlay],[[0,1,2],[6,7,8]])
            self.assertGreater(panel.overlay[1].color[1],panel.overlay[0].color[1])
            panel.set_state({"changes":{"0:0:0":{"role":"ignore"}}})
            self.assertEqual(panel.functions_for("0:0:0"),set())
            self.assertEqual([o.indices.tolist() for o in panel.overlay],[[6,7,8]])
            panel.history(False)
            self.assertEqual(panel.functions_for("0:0:0"),{"brake","rear"})
            panel.functions.setCurrentIndex(panel.functions.findData("brake"))
            self.assertTrue(all(not any(o.color) for o in panel.overlay))
            panel.braking.setChecked(True)
            self.assertTrue(all(any(o.color) for o in panel.overlay))
            self.assertEqual(sum(len(o.indices) for o in panel.overlay),6)
        panel.close()
        app.processEvents()

    def test_mixed_primitive_filter_uses_disjoint_areas_before_expansion(self):
        import numpy as np
        from types import SimpleNamespace
        from lighting_panel import LightingPanel
        from lamp_preview import surface_roles
        app=QApplication.instance() or QApplication([])
        doc={"nodes":[dict(name="Housing")],"materials":[dict(name="Bulb")]}
        lamps={"0:0:0":dict(role="low",material=0,yaw=0,confidence="high"),
               "0:0:3":dict(role="daytime",material=0,yaw=0,confidence="medium")}
        clusters={"0:0:0":[0,1,2],"0:0:3":[3,4,5,6,7,8]}
        offers=list(surface_roles(doc,[],{},lamps,clusters,{},set(),{}))
        self.assertEqual([(k,r) for k,r,_,_ in offers],[("0:0:0","low"),("0:0:3","daytime")])
        view=SimpleNamespace(rows=[],part_keys=[(0,0)],parts=[(None,np.arange(12))],update=lambda:None)
        host=SimpleNamespace(doc=doc,p={"config":{}},view=view,lighting_dialog=lambda:None)
        panel=LightingPanel(host)
        panel.token=(1,2)
        panel.digest="example"
        panel.warning=""
        panel.prims={"0:0":{"material":0}}
        panel.rear={}
        panel.islands={"0:0":{i:list(range(i,i+3)) for i in [0,3,6,9]}}
        panel.auto={"0:0":{v:(r,"Auto medium",None) for k,r,ids,item in offers for v in ids}}
        panel.rebuild()
        self.assertEqual(panel.tree_items["0:0"].childCount(),0)
        self.assertEqual(panel.state("0:0"),(None,"Mixed"))
        idx=panel.functions.findData("daytime")
        self.assertTrue(panel.functions.itemText(idx).endswith("1"))
        panel.functions.setCurrentIndex(idx)
        panel.preview.setChecked(True)
        self.assertEqual(panel.overlay[0].indices.tolist(),[3,4,5,6,7,8])
        self.assertFalse(panel.tree_items["0:0:6"].isHidden())
        self.assertTrue(panel.tree_items["0:0:0"].isHidden())
        self.assertFalse(panel.tree_items["0:0"].flags() & Qt.ItemIsSelectable)
        self.assertEqual(panel.state("0:0:9"),(None,"Unassigned"))
        edits={"0:0:3":{"role":"ignore"}}
        host.p["config"]["lighting"]={"changes":edits}
        panel.rebuild()
        self.assertEqual(panel.overlay[0].indices.tolist(),[6,7,8])
        edits["0:0:6"]={"role":"tail","strength":2}
        panel.rebuild()
        self.assertTrue(panel.functions.itemText(idx).endswith("missing"))
        self.assertTrue(panel.tree_items["0:0"].isHidden())
        self.assertFalse(panel.overlay)
        panel.functions.setCurrentIndex(panel.functions.findData("tail"))
        self.assertEqual(panel.overlay[0].indices.tolist(),[6,7,8])
        self.assertEqual(panel.state("0:0:0")[0],"low")
        panel.close()
        app.processEvents()

    def test_edit_restore_and_reopen(self):
        app=QApplication.instance() or QApplication([])
        with patch("main.runners.detect"):
            host=Studio()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        host.open(Path(__file__).resolve().parents[1]/"tests/fixtures/panel_vehicle/panel_vehicle.vehicle")
        host.navigate(11)
        panel=host.lighting
        self.assertIs(host.view.lighting,panel)
        self.assertTrue(panel.auto)
        panel.tree_items["8:0"].setSelected(True)
        self.assertTrue(panel.overlay)
        panel.tree.clearSelection()
        self.assertFalse(panel.overlay)
        for key in ("8:0","17:0"):panel.tree_items[key].setSelected(True)
        panel.role.setCurrentIndex(0)
        panel.strength.setValue(6)
        panel.apply()
        self.assertEqual(len(panel.changes),2)
        panel.refresh(True)
        cfg=json.loads(json.dumps(host.p["config"]))
        self.assertTrue(resolve(host.doc,host.data,cfg))
        self.assertEqual(cfg["lighting"]["changes"]["8:0"]["strength"],6)
        panel.change({"role":"ignore"})
        self.assertEqual(panel.state("8:0")[0],"ignore")
        panel.history(False)
        self.assertEqual(panel.state("8:0")[0],"daytime")
        panel.history(True)
        self.assertEqual(panel.state("8:0")[0],"ignore")
        panel.change(None)
        self.assertFalse(panel.changes)
        host.hide()
        app.processEvents()
