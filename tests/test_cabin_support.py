"""An unlabeled passenger seat requires two supported positions and a driver."""
import unittest
from unittest.mock import patch
import numpy as np

from test_occupant_fit import scene, add, geometry
from occupant_fit import automatic_seats
from glb_geometry import GeometryDocument
import grip_regions


def box(x,y,z,w,l,h):
    corners = np.array([[x+i*w/2,z+k*h/2,-y-j*l/2] for i in (-1,1)
                        for j in (-1,1) for k in (-1,1)])
    faces = [(0,2,6,4),(1,5,7,3),(0,1,3,2),(4,6,7,5),(2,3,7,6),(0,4,5,1)]
    return [corners[i] for a,b,c,d in faces for i in (a,b,c,a,c,d)]


def cabin(*, both=True, backs=True, extra=False, track=1.6, span=2.8):
    source,config,ref = scene(track,span)
    doc = GeometryDocument(source)
    points = []
    for side in (-1,1) if both else (-1,):
        x = .4*side
        y = 0 if side<0 else -.10
        z = .1 if side<0 else .13
        points += box(x,y,z-.06,.46,.54,.12)
        if backs or side<0:
            points += box(x,y-.27,z+.30,.46,.22,.68)
        if extra and side>0:
            points += box(x,.04,z-.06,.46,.54,.12)
    points.extend([[-.40,0.,0.],[-.40,.53,0.],[-.39,.53,.01]])
    data = geometry(doc,"",points)
    return doc,data,config,ref


class CabinSupportTests(unittest.TestCase):
    def test_driver_reach_and_staggered_passenger_surface(self):
        for track,span in ((1.6,2.8),(1.72,2.46)):
            doc,b,cfg,ref = cabin(track=track,span=span)
            seats,log = automatic_seats(doc,b,cfg,ref,steering=[-.4,.33,.41])
            left,right = log["sides"]["left"],log["sides"]["right"]
            self.assertEqual(left["method"],"steeringEstimate")
            np.testing.assert_allclose(left["target"],[-.4,0,.1])
            self.assertEqual(right["method"],"pairedCushion")
            self.assertEqual(set(seats),{"left","right"})
            driver,other = right["supportPair"].values()
            expected = np.subtract(other,driver)
            np.testing.assert_allclose(np.subtract(right["target"],left["target"])[1:],expected[1:])
            np.testing.assert_allclose(seats["right"]["position"],[.4,.1*1.6/track+.03,.10],atol=1.e-6)
            self.assertFalse(any("no reliable" in m for m in log["warnings"]))

    def test_refuse_single_missing_back_ambiguous_and_incompatible_seats(self):
        for change in (dict(both=False),dict(backs=False),dict(extra=True)):
            with self.subTest(change=change):
                _,log = automatic_seats(*cabin(**change),steering=[-.4,.33,.41])
                self.assertEqual(log["sides"]["right"]["method"],"donor")
        doc,b,cfg,ref = cabin()
        for steering in ([.4,.33,.41],None):
            _,log = automatic_seats(doc,b,cfg,ref,steering=steering)
            self.assertEqual(log["sides"]["right"]["method"],"donor")

    def test_split_centre_inserts_need_actual_contact(self):
        from cabin_support import measure, assemble
        def piece(corners):
            v = np.asarray(corners)+[.23,0,0]
            return measure(v,np.arange(len(v)),1)
        frame = []
        for x in (-.135,.135):
            frame.extend(box(x,0,.05,.04,.27,.09))
        frame.extend(box(0,.15,.05,.31,.03,.09))
        surround = piece(frame)
        self.assertEqual(assemble([surround]),())
        left,right = [piece(box(x,0,.033,.08,.23,.05)) for x in (-.045,.045)]
        self.assertEqual(assemble([surround,left]),())
        insert, = assemble([surround,left,right])
        self.assertAlmostEqual(insert.height,.058)

    def test_duplicate_instance_cannot_supply_a_partial_seat_pair(self):
        doc,b,cfg,ref = cabin()
        doc["scenes"][0]["nodes"].append(doc["scenes"][0]["nodes"][-1])
        _,log = automatic_seats(doc,b,cfg,ref,steering=[-.4,.33,.41])
        self.assertEqual(log["sides"]["right"]["method"],"donor")

    def test_evidence_precedence_and_per_document_reuse(self):
        doc,b,cfg,ref = cabin()
        with patch("grip_regions._find",wraps=grip_regions._find) as scan:
            for _ in range(2):
                _,log = automatic_seats(doc,b,cfg,ref,steering=[-.4,.33,.41])
                self.assertEqual(log["sides"]["right"]["method"],"pairedCushion")
            self.assertEqual(scan.call_count,1)
            add(doc,name="seat_pside_f",translation=[.36,.1,0])
            _,log = automatic_seats(doc,b,cfg,ref,steering=[-.4,.33,.41])
            self.assertEqual(log["sides"]["right"]["method"],"joint")
            edit = dict(position=[.44,.14,-.01],confidence="Manual")
            cfg["seat_preview"] = dict(right=edit)
            seats,log = automatic_seats(doc,b,cfg,ref,steering=[-.4,.33,.41])
            self.assertEqual(seats["right"],edit)
            self.assertEqual(log["sides"]["right"]["method"],"manual")
            self.assertEqual(scan.call_count,1)
