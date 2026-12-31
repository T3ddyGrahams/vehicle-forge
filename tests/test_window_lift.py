"""Closed glass must survive native window controller initialization."""
import unittest
from types import SimpleNamespace
import numpy as np

from articulation import _constrain_anchors, Rig


class LiftRestTests(unittest.TestCase):
    def fixture(self, support="doorcard_pside_r", translate=True):
        self.parents = ["chassis",support,"window_rr_mover","window_rr"]
        if not support:
            self.parents.pop(1)
        self.s = [dict(name=name, index=i, parent=i-1 if i else None,
                       pivot=[i*.2,-i*.05,i*.125]) for i,name in enumerate(self.parents)]
        n=len(self.s)
        self.m = n-2
        self.rig = Rig()
        self.target=np.array([.78,-.31,.45])
        self.shift=np.array([.03,-.05,.08])
        if translate and support:
            self.rig.positions[support]=self.shift+np.array(self.s[1]["pivot"])
        self.origin=np.array(self.s[self.m]["pivot"])
        self.rig.positions["window_rr_mover"]=self.target
        self.rig.details["window_rr"]=dict(anchor="window_rr_mover",joint="window_rr",
                                             pivot=self.target.tolist())
        self.g=SimpleNamespace(bones=np.zeros((n+1,8),int),blocks=np.zeros((1,8),int),
                               decode=lambda x:x, project=lambda cell,x:x)
        self.g.bones[:,4]=65535
        self.g.bones[self.m,4]=1

    def test_inherit_parent_rest_and_put_exact_target_on_free_sheet(self):
        for support in ("doorcard_pside_r","door_pside_r",None):
            for manual in (False,True):
                with self.subTest(support=support,manual=manual):
                    self.fixture(support)
                    cfg=dict(pivots={"window_rr":self.target.tolist()}) if manual else {}
                    _constrain_anchors(self.rig,self.g,self.s,cfg)
                    self.assertNotIn("window_rr_mover",self.rig.positions)
                    np.testing.assert_array_equal(self.rig.positions["window_rr"],self.target)
                    detail=self.rig.details["window_rr"]
                    np.testing.assert_allclose(detail["liftRest"],self.origin+(self.shift if support else 0))
                    self.assertEqual(detail["pivot"],self.target.tolist())
                    self.assertEqual(detail["anchor"],"window_rr_mover")
                    self.assertFalse(self.rig.warnings)

    def test_unbound_trim_follows_pane_without_retargeting_its_own_local_pose(self):
        self.fixture(None)
        self.s.append(dict(index=3,name="trim",parent=2,pivot=[.45,.05,.22]))
        self.g.bones[3,1:5]=[2,65535,65535,65535]
        _constrain_anchors(self.rig,self.g,self.s,{})
        self.assertNotIn("trim",self.rig.positions)
        self.assertNotIn("window_rr_mover",self.rig.positions)
        np.testing.assert_array_equal(self.rig.positions["window_rr"],self.target)

    def test_unsupported_slider_keeps_the_constrained_path(self):
        for reason in ("child","sibling","bound","free","static","outside","wrong"):
            with self.subTest(reason=reason):
                self.fixture()
                if reason in ("child","sibling"):
                    self.s.append(dict(index=4,name="fixed",parent=3 if reason=="child" else 2,pivot=[0.,0.,0.]))
                if reason=="bound":self.g.bones[3,4]=1
                if reason=="free":self.g.bones[2,4]=65535
                if reason=="static":self.rig.static_panes.add("window_rr")
                if reason=="wrong":self.rig.details["window_rr"]["joint"]="window_lr"
                if reason=="outside":self.g.project=lambda cell,x:np.maximum(x,self.target)
                _constrain_anchors(self.rig,self.g,self.s,{})
                self.assertNotIn("window_rr",self.rig.positions)
                self.assertNotIn("liftRest",self.rig.details["window_rr"])
                np.testing.assert_array_equal(self.rig.positions["window_rr_mover"],self.target)

    def test_unrepresentable_override_on_bound_sheet_stays_an_error(self):
        self.fixture()
        self.g.bones[3,4]=1
        self.g.project=lambda cell,x:x*.5
        with self.assertRaisesRegex(ValueError,"outside"):
            _constrain_anchors(self.rig,self.g,self.s,dict(pivots={"window_rr":self.target.tolist()}))
