"""A single verified tail strip may serve existing surfaces on its own panel."""
from types import SimpleNamespace
import unittest

from signal_lamps import socket, surfaces
from vehicle_lighting import bindings


class TailStripTests(unittest.TestCase):
    def setUp(self):
        self.points = {"taillight_l":[-.8,-2.,.4],"taillight_r":[.8,-2.,.4],
                       "taillight_m":[0.,-2.1,.4],"taillight_m_glass":[0.,-2.1,.4]}
        self.moving = {"taillight_m":"boot","taillight_m_glass":"boot"}

    def test_existing_controllers_come_first_and_centre_is_only_for_running_lights(self):
        for name in ("taillight_l","taillight_r"):
            self.assertEqual(socket(name,None,self.points,self.moving),name)
            self.assertEqual(socket(name,"boot",self.points,self.moving),"taillight_m")
            self.assertIsNone(socket(name,"bonnet",self.points,self.moving))
            self.assertEqual(socket(name,None,{"taillight_m":[.0005,-2.,.4]},{}),"taillight_m")
        for stem in ("brakelight","reversinglight","indicator"):
            self.assertIsNone(socket(stem+"_l","boot",self.points,self.moving))
        for name in ("brakelight","reversinglight"):
            self.assertIsNone(socket(name+"_l",None,{name+"_m":[0.,-2.,.4]},{}))

    def test_ambiguous_off_centre_and_unpaired_auxiliaries_do_not_take_over(self):
        for point in (None,[.002,-2.,.4],[float("nan"),-2.,.4],[0.,float("inf"),.4]):
            points=dict(self.points,taillight_m=point)
            self.assertIsNone(socket("taillight_l","boot",points,self.moving))
        for extra in ("taillight_r","taillight_m1","taillight_m2","taillight_l1"):
            points=dict(self.points,**{extra:[.2,-2.,.4]})
            moving=dict(self.moving,**{extra:"boot"})
            self.assertIsNone(socket("taillight_l","boot",points,moving))
            self.assertEqual(socket(extra,"boot",points,moving),extra)

    def test_one_surface_never_creates_a_second_or_changes_a_manual_mask(self):
        doc=dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"),
                 nodes=[dict(mesh=0)],meshes=[dict(primitives=[
                     dict(material=0,extras=dict(gta5LightChannel=3))])])
        app=dict(automotive=[dict(name="tail",role="light",notes=[])],materials=[{}])
        lamps={"0:0:0":dict(material=0,yaw=180.,role="tail",side="left",label="tail")}
        regions={"0:0:0":[0,1,2]}
        bones=[dict(name=name,index=i,parent=parent,pivot=self.points.get(name))
               for i,(name,parent) in enumerate((("chassis",None),("boot",0),
                                               ("taillight_m",1),("taillight_m_glass",2)))]
        rig=SimpleNamespace(selected={(0,0):"trunk"},joints={"trunk":"boot"})
        damage=SimpleNamespace(regions={0:0,1:1,2:1,3:1})
        anchors=bindings(lamps,app["automotive"],bones,regions)
        owners,report=surfaces(doc,{},app,lamps,regions,anchors,{}, {},{},bones,rig,damage)
        self.assertEqual(anchors,{})
        self.assertEqual(owners,{(0,0):dict.fromkeys(range(3),"taillight_m")})
        self.assertEqual(set(report),{"0:0:0"})
        self.assertEqual(report["0:0:0"]["requested"],"taillight_l")
        self.assertEqual(report["0:0:0"]["joint"],"taillight_m")
        manual={"0:0:0":((0,0),0,[0,1,2],dict(role="tail",mask="Solid"))}
        slots={(0,0):dict.fromkeys(range(3),7)}
        self.assertEqual(surfaces(doc,{},app,lamps,regions,anchors,{},manual,slots,bones,rig,damage),({},{}))
        self.assertEqual(slots,{(0,0):dict.fromkeys(range(3),7)})
        del damage.regions[2]
        owners,report=surfaces(doc,{},app,lamps,regions,anchors,{}, {},{},bones,rig,damage)
        self.assertFalse(owners)
        self.assertFalse(report)  # unchanged static running-light fallback
