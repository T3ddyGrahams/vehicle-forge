"""One continuous source lens spanning two independently positioned outputs."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import light_circuits as lc
from emitter_layout import layout
from signal_lamps import surfaces
from vehicle_lighting import fit_emitters


BOUNDS = [[-1., 0., -2.1], [1., 1., 2.1]]
PAIR = ("taillight_l", "taillight_r")
KEY = "0:0:0"


def board(channel=3, *, xs=(-.8, -.79, -.73, .8), z=2., disconnected=False):
    # Very uneven tessellation. The last two triangles cross the centreline.
    v = np.array([[x,y,z] for x in xs for y in (.4,.5)], dtype="<f4")
    faces = np.array([[n+x for x in face] for n in range(0,len(v)-2,2)
                      if not (n==2 and disconnected)
                      for face in ((0,1,3),(3,2,0))], dtype="<u2")
    prim = dict(attributes=dict(POSITION=0), indices=1, material=0)
    doc = dict(nodes=[dict(mesh=0)], scenes=[dict(nodes=[0])],
               meshes=[dict(primitives=[prim])],
               bufferViews=[dict(buffer=0,byteLength=v.nbytes),
                            dict(buffer=0,byteOffset=v.nbytes,byteLength=faces.nbytes)],
               accessors=[dict(count=len(v),type="VEC3",componentType=5126,bufferView=0),
                          dict(count=faces.size,type="SCALAR",componentType=5123,bufferView=1)])
    if channel:
        doc.update(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="fixture"))
        prim["extras"] = dict(gta5LightChannel=channel)
    return doc,v.tobytes()+faces.tobytes(),{KEY:list(range(len(v)))}


def stock():
    row = lc.Wiring(1, (4,), (2,3))
    points = []
    for name in PAIR:
        k = lc.hash32(name)
        points.append(lc.Lamp(k,k,lc._TAIL,99,(0.,0.,0.),b""))
    ids = tuple(p.logical for p in points)
    return lc.Index({lc.identity("unit"):(row,)},{4:tuple(points)},
                    {2:(lc.POSITION_COMMAND,ids),3:(lc._SHARED,ids)},{},
                    steps={(k,i):(1<<16,1<<16) if k==2 else (1<<16,0)
                           for i in ids for k in (2,3)})


class CentreLamps(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(orientation=[0.,0.,0.,1.],donor="unit")
        self.bones = [dict(name=name,index=i,parent=0 if i else None,pivot=[x,-1.7,.3])
                      for i,(name,x) in enumerate(zip(("chassis",*PAIR,"boot"),(0.,-.5,.5,0.)))]
        self.damage = SimpleNamespace(regions={0:0,1:0,2:0,3:1})
        self.rig = SimpleNamespace(selected={},joints={"trunk":"boot"})
        self.index = stock()
        self.lamp = dict(role="tail",side="center",yaw=180.,material=0,label="Tail lamp",confidence="high")
        self.row = dict(name="strip",role="light",notes=[])
        self.doc,self.blob,self.regions = board()

    def plan(self):
        lamps = {KEY:dict(self.lamp)}
        fit_emitters(self.doc,self.blob,self.cfg,lamps,self.regions,bounds=BOUNDS)
        appearance = dict(automotive=[self.row],materials=[dict(emissiveFactor=[1.,0.,0.])])
        slots = {}
        with patch.object(lc,"catalogue",return_value=self.index):
            owners,signals = surfaces(self.doc,self.cfg,appearance,lamps,self.regions,{}, {}, {},slots,
                                      self.bones,self.rig,self.damage,contacts={"unused":{}})
        records = layout(self.doc,self.cfg,lamps,self.regions,{},self.bones,np.eye(4),BOUNDS,
                         emitters=lamps,switches=signals)
        return owners,signals,records,slots

    def test_one_surface_two_on_lens_origins_and_no_third_projector(self):
        for channel,joint in ((3,PAIR[0]),(4,PAIR[1]),(None,PAIR[0])):
            self.doc,self.blob,self.regions = board(channel)
            owners,signals,records,slots = self.plan()
            self.assertEqual(owners[(0,0)],dict.fromkeys(range(8),joint))
            self.assertEqual(set(signals),{KEY})
            self.assertEqual(signals[KEY]["requested"],"taillight_m")
            self.assertTrue(signals[KEY]["sharedSwitch"])
            self.assertEqual(signals[KEY]["mode"],"switch")
            self.assertEqual(len(set(slots[(0,0)].values())),1)
            self.assertEqual(set(records),{"joint:"+name for name in PAIR})
            for name,x in zip(PAIR,(-.4,.4)):
                record = records["joint:"+name]
                self.assertEqual(record[3],"Detected geometry")
                np.testing.assert_allclose(record[1],[x,.45,2.],atol=1.e-6)

    def test_separated_off_centre_short_or_front_geometry_is_not_a_bilateral_lens(self):
        for kw in [dict(disconnected=True,xs=(-.8,-.25,.25,.8)),dict(xs=(-.1,.1)),
                   dict(xs=(-.14,.91)),dict(z=-2.)]:
            self.doc,self.blob,self.regions = board(**kw)
            self.assertNotIn(KEY,self.plan()[1])

    def test_no_shared_owner_for_other_lids_damage_manual_artwork_or_overrides(self):
        for cfg in [dict(import_mode="manual"),dict(light_positions={KEY:[.1,.4,2.]}),
                    dict(light_positions={"joint:taillight_r":[.5,.4,2.]}),
                    dict(material_overrides={"strip":"gloss"})]:
            with patch.dict(self.cfg,cfg):
                self.assertNotIn(KEY,self.plan()[1])
        for obj,change in [(self.row,dict(authoredEmission=True)),(self.lamp,dict(explicit=True)),
                           (self.doc,dict(extensionsUsed=["KHR_lights_punctual"])),
                           (self.rig.selected,{(0,0):"trunk"}),(self.damage.regions,{2:1}),
                           (self.bones[1],dict(parent=3)), (self.bones[1],dict(pivot=[-.1,-1.7,.3]))]:
            with patch.dict(obj,change):
                self.assertNotIn(KEY,self.plan()[1])

    def test_only_verified_front_edits_retain_the_rear_switch_and_both_origins(self):
        from signal_lamps import resolve
        lamps = {KEY:dict(self.lamp)}
        fit_emitters(self.doc,self.blob,self.cfg,lamps,self.regions,bounds=BOUNDS)
        ids = [0,1,2]
        edit = dict(role="daytime",mask="Solid",strength=0.,color=[1.,1.,1.])
        front = "1:0:0"
        manual = {front:((1,0),1,ids,edit)}
        leds = {front:(1,"left",ids)}

        def check(changes, mapped, scan, expected, **options):
            cfg = dict(self.cfg,lighting=dict(changes=changes),**options)
            data = dict(manual=mapped,leds=scan,all_emitters=lamps,regions=self.regions,rear={})
            appearance = dict(automotive=[self.row],materials=[dict(emissiveFactor=[1.,0.,0.])])
            with patch.object(lc,"catalogue",return_value=self.index), patch("mirror_contacts.plan",return_value={}):
                _,signals = resolve(self.doc,cfg,"unit",appearance,data,{}, {},self.bones,self.rig,self.damage)
            records = layout(self.doc,cfg,lamps,self.regions,{},self.bones,np.eye(4),BOUNDS,
                             emitters=lamps,switches=signals)
            self.assertEqual(KEY in signals,expected)
            if expected:
                self.assertTrue(signals[KEY]["sharedSwitch"])
                self.assertEqual(signals[KEY]["joint"],PAIR[0])
                for name,x in zip(PAIR,(-.4,.4)):
                    np.testing.assert_allclose(records["joint:"+name][1],[x,.45,2.],atol=1.e-6)
            else:
                self.assertEqual(records["joint:"+PAIR[0]][3],"Fitted donor")

        check({front:edit},manual,leds,True)
        check({"1:0":edit},manual,leds,True)
        for scan in (None, {}, {front:(1,"left",ids,False,"reverse")},
                     {front:(1,"left",[0,1])}, {front:(2,"left",ids)}):
            check({front:edit},manual,scan,False)
        check({front:edit},manual,leds,False,import_mode="manual")
        check({front:edit},manual,leds,False,light_positions={"joint:taillight_l":[-.4,.5,2.]})
        check({front:edit,"0:0:9":edit},manual,leds,False)
        for role in ("tail","brake","ignore","reverse","side","rear"):
            with patch.dict(edit, role=role):
                check({front:edit},manual,leds,False)
        # Disjoint island on the same rear primitive is still a local edit.
        neighbor = "0:0:8"
        check({front:edit,neighbor:edit}, {**manual,neighbor:((0,0),0,[8,9,10],edit)},
              {**leds,neighbor:(0,"right",[8,9,10])},False)

    def test_native_socket_wins(self):
        self.bones.append(dict(name="taillight_m",index=4,parent=0,pivot=[0.,-1.6,.4]))
        self.damage.regions[4] = 0
        owners,signals,records,_ = self.plan()
        self.assertEqual(set(owners[(0,0)].values()),{"taillight_m"})
        self.assertNotIn("sharedSwitch",signals[KEY])
        self.assertEqual(records["joint:taillight_r"][3],"Fitted donor")

    def test_same_rules_not_just_same_names_and_variants(self):
        from dataclasses import replace
        def capable():
            with patch.object(lc,"catalogue",return_value=self.index):
                return lc.independent_tail_pair("unit")
        self.assertTrue(capable())
        a,b = self.index.sets[4]
        ids = (a.logical,b.logical)
        for key,steps in [((2,a.logical),(1<<16,)),((2,a.logical),()),
                          ((3,b.logical),(0,1<<16)),((3,b.logical),(9<<16,0))]:
            with patch.dict(self.index.steps,{key:steps}):
                self.assertFalse(capable())
        with patch.dict(self.index.steps,{(2,i):(0,0) for i in ids}):
            self.assertFalse(capable())
        for changes in [{2:(lc._SIDE["l"],ids)}, {3:(lc._SHARED,(a.logical,))},
                        {3:(lc.POSITION_COMMAND,ids)}, {2:(lc.POSITION_COMMAND,(a.logical,*ids))}]:
            with patch.dict(self.index.controls,changes):
                self.assertFalse(capable())
        for points in [(a,),(a,b,a),(a,replace(b,variant=a.variant+1)),(a,replace(b,logical=a.logical)),
                       (a,replace(b,offset=(float("nan"),0,0))),(a,replace(b,kind=lc._SIGNAL))]:
            with patch.dict(self.index.sets,{4:points}):
                self.assertFalse(capable())
        from lamp_catalog import TAIL_AUX_KIND
        aux = [replace(v,kind=TAIL_AUX_KIND,logical=v.logical+1) for v in (a,b)]
        with patch.dict(self.index.sets,{4:(a,b,*aux)}):
            self.assertTrue(capable())
            with patch.dict(self.index.controls,{3:(lc._SHARED,(*ids,aux[0].logical))}):
                self.assertFalse(capable())
