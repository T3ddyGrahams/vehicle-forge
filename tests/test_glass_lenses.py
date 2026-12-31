"""Transparent lamp covers can be nested under the wrong glass damage owner."""
import unittest

import numpy as np

from pane_parts import separate_lenses


SHEET = np.array([[-.7,-.3,0],[.7,-.3,0],[.6,.3,.2],[-.6,.3,.2]])
LIGHT = np.array([[-.25,0,.4],[.25,0,.4],[.25,.04,.41],[-.25,.04,.41],[0,.02,.409]])
GLASS = np.vstack((LIGHT,LIGHT+[0.,0.,.0015]))


class GlassLenses(unittest.TestCase):
    def split(self, *, lamp=LIGHT, cover=GLASS, owner=3, controls=None, explicit=None, extra=False, scale=1):
        parent = ("trunk",3)
        sheets = {(4,0):(4,SHEET*scale), (5,9):(4,cover*scale)}
        panel = {(3,0):(3,SHEET*scale), (6,2):(owner,lamp*scale)}
        emitters = {(6,2)}
        if extra:
            panel[7,1] = owner,lamp*scale
            emitters.add((7,1))
        nodes = {4:(("windscreen_r",4),parent),5:(("windscreen_r",4),parent)}
        parts = {"windscreen_r":sheets,"trunk":panel}
        pairs = separate_lenses(parts,("windscreen_r",),nodes,emitters,controls or {},explicit or {})
        self.assertIn((4,0),sheets)
        self.assertIn((6,2),panel)
        self.assertEqual((5,9) in panel,bool(pairs))
        self.assertEqual((5,9) in sheets,not pairs)
        if pairs:
            self.assertEqual(panel[5,9][0],3)
            np.testing.assert_array_equal(panel[5,9][1],cover*scale)
        return pairs

    def test_confirmed_cover_follows_lamp_panel_not_window_damage(self):
        for scale in (.01,1.,100.):
            self.assertEqual(self.split(scale=scale),{(5,9):(6,2)})

    def test_same_bounds_are_not_enough(self):
        # The fifth point moves within the same bounding box.
        mismatch = LIGHT.copy()
        mismatch[-1,0] = .14
        for params in (dict(lamp=mismatch),dict(lamp=LIGHT+.1),dict(cover=GLASS[:-2]+.01),
                       dict(cover=SHEET,lamp=SHEET),dict(owner=9),dict(extra=True)):
            with self.subTest(params=params):
                self.assertEqual(self.split(**params),{})

    def test_manual_choices_take_precedence(self):
        for params in (dict(controls={"mode":"manual"}),dict(explicit={(5,9):"windscreen_r"}),
                       dict(explicit={(6,2):"trunk"}),dict(controls={"pivots":{"trunk":[0,0,0]}}),
                       dict(controls={"parts":{"windscreen_r":"Parent"}})):
            with self.subTest(params=params):
                self.assertEqual(self.split(**params),{})
