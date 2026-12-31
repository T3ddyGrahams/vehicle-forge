"""Make native lamp ownership and pose checks independent of game assets."""
import struct
from types import SimpleNamespace
import unittest

import numpy as np
from lamp_pose import aim_headlights, translate, verify_lamp_pose
from vehicle_lighting import bindings
from light_assignments import apply_edits, masked_sources, unbound_assignments


class NativeLighting(unittest.TestCase):
    def test_explicit_region_wins_over_auto_but_multiple_explicit_are_ambiguous(self):
        lamps = {"1:0:0":dict(role="low", side="left", material=0, label="light"),
                 "2:0:0":dict(role="low", side="left", material=0, label="", manual=True, explicit=True)}
        manual = {"2:0:0":((2,0),0,[0,1,2],dict(role="low"))}
        def owners():
            return bindings(lamps, [dict(role="light")], [dict(name="headlight_l")],
                            {key:[0,1,2] for key in lamps})
        self.assertEqual(owners(), {(2,0):dict.fromkeys(range(3),"headlight_l")})
        self.assertFalse(list(unbound_assignments(manual, owners())))
        lamps["1:0:0"].update(explicit=True, manual=True)
        self.assertEqual(owners(), {})
        self.assertEqual(list(unbound_assignments(manual,owners())), ["2:0:0"])

    def test_emission_mask_survives_non_lamp_parent(self):
        from complex_drawable import compatible_samplers
        material = {"emissiveTexture":{"index":2}}
        row = dict(name="shared", shader="412da645", role="gloss", notes=[])
        item = dict(role="low", mask="Source emission", strength=6., color=[1.,.5,.1])
        edits = {"2:0:0":((2,0),0,[0,1,2],item)}
        active = masked_sources(edits)
        self.assertEqual(active,{0})
        filtered,_ = compatible_samplers(material, row)
        self.assertNotIn("emissiveTexture", filtered)
        with self.assertRaisesRegex(ValueError,"emission map"):
            apply_edits(dict(materials=[filtered],automotive=[row]), edits, {}, set(), {})
        ready,_ = compatible_samplers(material,dict(row,shader="5a693bbe"))
        a = dict(materials=[ready],automotive=[row])
        apply_edits(a, edits, {}, set(), {})
        self.assertEqual(a["materials"][1]["emissiveTexture"],material["emissiveTexture"])
        self.assertEqual(row["shader"],"412da645")
        self.assertEqual(a["automotive"][1]["shader"],"5a693bbe")
        item["mask"]="Solid"
        self.assertFalse(masked_sources(edits))

    def test_nested_signal_keeps_absolute_target_when_beam_turns(self):
        for side in "lr":
            with self.subTest(side=side):
                head,signal="headlight_hi_"+side,"indicator_"+side+"f"
                names=["body",head,signal,signal+"_glass",head+"_glass"]
                parents=[None,0,1,2,1]
                data=bytearray(4096)
                ptr={124:200,240:400,248:900,256:1500,160:2100,2132:2300}
                fragment=SimpleNamespace(draw=100,ptr=ptr.get,v=data)
                struct.pack_into("<H",data,308,len(names))
                struct.pack_into("<Q",data,160,2100)
                bones=[]
                for i,(name,parent) in enumerate(zip(names,parents)):
                    bones.append(dict(index=i,parent=parent,name=name,translation=[0]*3,
                                      pivot=[0]*3,bind_matrix=np.eye(4)))
                    struct.pack_into("<H",data,400+80*i+70,parent if i else 65535)
                    struct.pack_into("<4f",data,400+80*i,0,0,0,1)
                    struct.pack_into("<4f",data,2300+48*i+32,0,0,0,1)
                    for start in (900,1500):
                        for row in range(4):
                            struct.pack_into("<4f",data,start+64*i+16*row,*np.eye(4)[row])
                positions={head:np.array([.5,2.,.4]),signal:np.array([.72,1.9,.45])}
                owners={k:"joint:"+k for k in positions}
                aims={owners[head]:[14.,-10.]}
                translate(fragment,bones,positions)
                aim_headlights(fragment,bones,positions,owners,aims)
                measured=verify_lamp_pose(fragment,bones,positions,owners,aims)
                np.testing.assert_allclose(measured[signal]["position"],positions[signal],atol=2e-6)
                self.assertGreater(measured[head]["forward"][0],.2)
                self.assertLess(measured[head]["forward"][2],-.15)
                struct.pack_into("<4f",data,400+80*2,0,0,0,1)
                with self.assertRaisesRegex(ValueError,"descriptor"):
                    verify_lamp_pose(fragment,bones,positions,owners,aims)
