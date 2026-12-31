"""The inspection controls use the same rigid roots and vertex IDs as export."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtWidgets import QApplication, QListWidget, QVBoxLayout, QWidget

from articulation import Rig
from donor_overlays import Scene
from occupant_fit import AXES
from panel_preview import PanelPreview, Pose
from preview_renderer import Preview, STRIDE
from viewport import Parts


def model():
    bones = [dict(name=name,parent=parent) for name,parent in (
        ("chassis",None),("door",0),("pane_mover",1),("window",2),
        ("bonnet",0),("bonnet_mesh",4),("boot",0),("boot_mesh",6))]
    rig = Rig(selected={(0,3):"door_left"},panes={(1,3):"window"},
              fixed_glass={(2,3):{**dict.fromkeys(range(3),"bonnet_mesh"),
                                  **dict.fromkeys(range(3,6),"boot_mesh")}})
    for role,root,joint in (("hood","bonnet","bonnet_mesh"),("trunk","boot","boot_mesh"),
                            ("door_left","door","door")):
        rig.joints[role]=joint
        rig.details[role]=dict(pivot=[0.,0.,0.],anchor=root,basis="Source hinge")
    rig.warnings.append("door_right: missing native hinge")
    doc = dict(meshes=[{"_source_primitives":[3]}])
    parts = Parts()
    frame = np.array([[-1.55]*3,[1.55]*3])
    for i in range(3):
        vertex = np.array([[0,0,-1]]*3+[[0,0,1]]*3+[[0,1,1]]*3,"f")
        normal = np.tile(np.array([[0,1,0]],"f"),(len(vertex),1))
        parts.append((0,0,vertex,normal,np.arange(len(vertex),dtype="u4")))
        parts.wheels.append(None)
    scene = Scene(parts,frame,[(i,0) for i in range(len(parts))],{},{},0.)
    return doc,scene,rig,bones,np.eye(4),np.eye(4)


class OpeningPose(unittest.TestCase):
    def test_partial_surfaces_preserve_fixed_vertices_normals_and_indices(self):
        pose=Pose(*model())
        saved=[tuple(a.copy() for a in entry[2:]) for entry in pose.parts]
        v,n,ix=pose.parts[2][2:]
        for _ in range(5):
            pose.set("hood",90)
            np.testing.assert_allclose(v[0],[0,1,0],atol=1.e-6)
            np.testing.assert_allclose(n[0],[0,0,1],atol=1.e-6)
            np.testing.assert_array_equal(v[3:],saved[2][0][3:])
            pose.set("trunk",90)
            np.testing.assert_allclose(v[3],[0,1,0],atol=1.e-6)
            np.testing.assert_array_equal(v[6:],saved[2][0][6:])
            pose.set("hood",0)
            pose.set("trunk",0)
        self.assertEqual(pose.parts.pose_dirty,{2})
        for original,current in zip(saved[2],(v,n,ix)):
            np.testing.assert_array_equal(original,current)

    def test_source_pivot_inverts_fit_without_stretching_the_rotation(self):
        doc,scene,rig,bones,fit,orientation=model()
        orientation[0,0]=orientation[2,2]=-1.
        fit[0,0],fit[1,1],fit[2,2]=.87,.87,1.3
        fit[:3,3]=[.1,-.2,.15]
        point=np.array([.15,.2,.3])
        rig.details["hood"]["pivot"]=AXES@(fit@orientation@np.r_[point,1.])[:3]
        pose=Pose(doc,scene,rig,bones,fit,orientation)
        np.testing.assert_allclose(pose.hinges["hood"],point)
        v=scene.parts[2][2]
        distance=np.linalg.norm(v[0]-point)
        for angle in range(0,90,7):
            pose.set("hood",angle)
            self.assertAlmostEqual(np.linalg.norm(v[0]-point),distance,places=6)
        scene.parts.fitted=True
        fitted=Pose(doc,scene,rig,bones,fit,orientation)
        np.testing.assert_allclose(fitted.hinges["hood"],scene.normalized(rig.details["hood"]["pivot"]))

    def test_renderer_only_refreshes_dirty_streams_and_rotates_authored_tangents(self):
        doc,scene,*details=model()
        pose=Pose(doc,scene,*details)
        pose.set("hood",90)
        scene.parts.source=[({"TANGENT":1},np.eye(3))]*3
        view=SimpleNamespace(parts=scene.parts,doc=doc)
        gpu=Preview.__new__(Preview)
        gpu.bases=[0,9,18]
        gpu.buffers=[11,12]
        gpu.draws=[(0,0,0,9,(),None)]*3
        gpu.environment=SimpleNamespace(atlas=SimpleNamespace(key=77))
        def fill(view,stream,*args):
            stream[:,19]=1.
            stream[:,21]=-1.
            return ()
        with patch.object(gpu,"fill",side_effect=fill), patch("preview_renderer.g") as gl:
            gpu._update_pose(view)
            gpu._update_pose(view)
        gl.glBufferSubData.assert_called_once()
        _,offset,size,stream=gl.glBufferSubData.call_args.args
        self.assertEqual((offset,size),(18*STRIDE*4,9*STRIDE*4))
        np.testing.assert_allclose(stream[0,18:22],[0,0,1,-1],atol=1.e-6)
        np.testing.assert_allclose(stream[3,18:22],[0,1,0,-1],atol=1.e-6)
        self.assertIsNone(gpu.environment.atlas.key)
        self.assertFalse(scene.parts.pose_dirty)


class OpeningControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_angles_toggle_all_reset_and_leaving_components(self):
        doc,scene,*details=model()
        parent=QWidget()
        self.addCleanup(parent.deleteLater)
        nav=QListWidget(parent)
        nav.addItems(["a","b","c","components"])
        nav.setCurrentRow(3)
        view=SimpleNamespace(parts=scene.parts,source_bounds=scene.frame,part_keys=scene.keys,
                             rows=[],update=Mock())
        ui=SimpleNamespace(nav=nav,doc=doc,data=b"",view=view,sync=Mock(),
                           p=dict(template="fixture",config={}))
        controls=PanelPreview(ui,QVBoxLayout(parent))
        with patch("panel_preview.read_task",side_effect=lambda u,l,f:f()), \
             patch("panel_preview._assignments",return_value=details):
            controls.check.click()
        self.assertFalse(controls.buttons["door_right"].isEnabled())
        self.assertIn("missing native hinge",controls.buttons["door_right"].toolTip())
        controls.buttons["door_left"].click()
        # The nested window and the entire door must rotate together.
        np.testing.assert_allclose(scene.parts[0][2],scene.parts[1][2])
        self.assertLess(scene.parts[1][2][3,0],-.9)
        controls.buttons["door_left"].click()
        self.assertEqual(controls.pose.angles["door_left"],0)
        controls.sliders["hood"].setValue(34)
        self.assertEqual(controls.pose.angles["hood"],34)
        controls.open.click()
        self.assertTrue(all(controls.pose.angles.values()))
        controls.close.click()
        self.assertFalse(any(controls.pose.angles.values()))
        controls.open.click()
        nav.setCurrentRow(0)
        self.assertIsNone(controls.pose)
        self.assertFalse(any(scene.parts.pose_turns.values()))
        self.assertEqual(ui.p["config"],{})
