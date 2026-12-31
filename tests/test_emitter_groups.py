"""An export boundary must not move or duplicate the optical origin."""
import unittest

import numpy as np

from emitter_layout import layout, compile_layout
from scene_output import SceneOutput
from automotive import plan
from light_assignments import analyze_emitters
from vehicle_lighting import bindings
from signal_lamps import surfaces
from types import SimpleNamespace


def assembled(function="indicator", *, fragments=True, swap=False, tagged=False,
              islands=False, distance=.10, depth=0., separate=False, pivot=None,
              manual=None, control_change=False, offset=0., scale=1., duplicate=False,
              sibling=False, boundary=None, reorder=None):
    role, channel, joint, sign = {
        "indicator":("indicator",5,"indicator_lf",-1),
        "low":("head light",1,"headlight_l",-1),
        "tail":("tail lamp",3,"taillight_l",1),
        "brake":("brake lamp",9,"brakelight_l",1),
        "reverse":("reverse",12,"reversinglight_l",1)
    }[function]
    g=SceneOutput()
    d=g.doc
    if tagged:
        d["extras"]=dict(sourceModel="fixture",sourceLightingVersion=1)
    else:
        d["asset"].pop("generator", None)
    d["nodes"]=[dict(mesh=0,translation=[offset,0.,0.],scale=[scale]*3)]
    d["scenes"][0]["nodes"]=[0]
    if pivot is not None:
        d["nodes"].append(dict(name=joint,translation=pivot))
        d["scenes"][0]["nodes"].append(1)
    mat = dict(name=role,emissiveFactor=[1.,1.,1.])
    d["materials"]=[mat,dict(mat),dict(name="body")]
    z=sign*1.95
    a,b,c,e = [(x,y,z) for x,y in ((-.81,.6),(-.57,.6),(-.57,.72),(-.81,.72))]
    chunks = [[a,b,c],[a,c,e]]
    if islands:
        first=np.array([[-.75,.6,z],[-.72,.6,z],[-.73,.63,z]])
        chunks = [first,first+[distance,0.,depth]]
    if reorder:
        rectangle = np.array([a,b,c,a,c,e])
        rectangle[:,0] = -.72 + (rectangle[:,0]+.81)*.25
        chunks = [rectangle + [delta,0.,0.] for delta in (-.08,0.,.08)]
        chunks[1] = reorder(chunks[1].copy())
    if duplicate:
        chunks[1]=chunks[0]
    if swap:
        chunks.reverse()
    if not fragments:
        chunks=[np.vstack(chunks)]
    parts=[dict(attributes=dict(POSITION=g.accessor(pts,"VEC3")),material=i if separate else 0)
           for i,pts in enumerate(chunks)]
    if tagged:
        for p in parts:
            p["extras"]=dict(gta5LightChannel=channel)
    parts.append(dict(attributes=dict(POSITION=g.accessor([(-1,0,-2),(1,0,-2),(0,1.3,2)],"VEC3")),material=2))
    d["meshes"]=[dict(primitives=parts)]
    cfg=dict(orientation=[0,0,0,1],wheels={})
    if manual is not None:
        cfg["light_positions"]={"joint:"+joint:manual}
    if sibling:
        d["nodes"][0].pop("mesh")
        d["nodes"][0]["children"] = list(range(1,1+len(parts)))
        d["meshes"] = [dict(primitives=[p]) for p in parts]
        d["nodes"].extend(dict(mesh=i,name=f"piece_{i}") for i in range(len(parts)))
        if boundary=="animated":
            d["animations"]=[dict(channels=[dict(target=dict(node=1,path="rotation"))])]
        if boundary=="tag":
            d["nodes"][1]["extras"]=dict(sourceJoint=8)
        if boundary=="skin":
            d["skins"]=[dict(joints=[1])]
        if boundary=="morph":
            d["meshes"][0]["primitives"][0]["targets"]=[dict(POSITION=parts[0]["attributes"]["POSITION"])]
        if boundary=="authored":
            cfg["articulation"]=dict(parts={"hood":"piece_0"})
        if boundary=="moving":
            d["nodes"][1]["name"]="door_lf"
        if boundary=="root":
            d["scenes"][0]["nodes"]=d["nodes"][0].pop("children")
    rows=plan(d)
    src=analyze_emitters(None,d,g.blob,cfg,rows)
    bones=[dict(name="chassis",index=0,parent=None,pivot=[0.,0.,0.]),
           dict(name=joint,index=1,parent=0,pivot=[-.92,-sign*1.35,1.])]
    lamps,regions=src["lamps"],src["regions"]
    mapping=bindings(lamps,rows,bones,regions)
    rig=SimpleNamespace(joints={},selected={},fixed_glass={},panes={},static_vertices={})
    bound,signals=surfaces(d,cfg,dict(automotive=rows,materials=list(d["materials"])),src["all_emitters"],
                           regions,mapping,src["rear"],src["manual"],{},bones,rig)
    assert sum(map(len,bound.values()))==sum(map(len,chunks))
    if control_change:
        signals["0:1:0"]["slot"]+=1
    matrix=np.diag([1./scale]*3+[1.])
    matrix[0,3]=-offset/scale
    records=layout(d,cfg,lamps,regions,mapping,bones,matrix,src["bounds"],
                   emitters=src["all_emitters"],switches=signals)
    points,owners,aims=compile_layout(records,cfg,matrix,lamps)
    return points[joint],records[owners[joint]][3],owners


def front_lenses(*,tagged=True, split=True, variant="low", gap=False, independent=False, override=None):
    """Use the importer representation, signal material writer and optical plan together."""
    from test_headlamp_lenses import SharedGeometry
    from native_materials import solid_png
    import light_circuits as lc
    import headlamp_lenses
    pair=SharedGeometry()
    pair.setUp()
    g=SceneOutput()
    d=g.doc
    d["nodes"]=[dict(mesh=0)]
    d["scenes"][0]["nodes"]=[0]
    role,channel = ("headlight",1) if variant=="low" else ("daytime",14)
    if tagged:
        d["extras"]=dict(sourceModel="fixture",sourceLightingVersion=1)
    else:
        d["asset"].pop("generator",None)
    view = g.view(solid_png([255,255,255,255]))
    d["images"]=[dict(bufferView=view,mimeType="image/png")]
    d["textures"]=[dict(source=0)]
    mat = dict(name=role,emissiveFactor=[1.,1.,1.],emissiveTexture=dict(index=0))
    d["materials"]=[mat,dict(name="body")]
    parts=[]
    bones=list(pair.table.values())
    for i,side in enumerate("lr"):
        sign = -1 if i==0 else 1
        a,b,c,e=[(x*sign,y,-1.89) for x,y in ((.8,.65),(.6,.65),(.6,.8),(.8,.8))]
        first,second=[a,b,c],[a,c,e]
        if gap:
            second = (np.array(second)+[.12*sign,0.,0.]).tolist()
        for points in ([first,second] if split else [first+second]):
            uv=[(.25,.25),(.5,.75),(.75,.25)]*(len(points)//3)
            prim=dict(attributes=dict(POSITION=g.accessor(points,"VEC3"),
                                      TEXCOORD_0=g.accessor(uv,"VEC2")),material=0)
            if tagged:
                prim["extras"]=dict(gta5LightChannel=channel+i)
            parts.append(prim)
        if variant=="daytime":
            for suffix in ("","_glass"):
                name = "drlight_"+side+"f"+suffix
                parent = len(bones)-1 if suffix else 1+3*i
                bones.append(dict(name=name,index=len(bones),parent=parent,pivot=[.68*sign,1.8,.7]))
        if independent:
            d["nodes"].append(dict(name="headlight_hi_"+side,translation=[.5*sign,.56,-1.86]))
            d["scenes"][0]["nodes"].append(i+1)
    for bone in bones:
        bone.setdefault("pivot",[0.,0.,0.])
        pair.damage.regions[bone["index"]] = pair.damage.regions.get(bone["index"],bone["index"])
    parts.append(dict(attributes=dict(POSITION=g.accessor([(-1,0,-2),(1,0,-2),(0,1.3,2)],"VEC3")),material=1))
    d["meshes"]=[dict(primitives=parts)]
    cfg=dict(orientation=[0,0,0,1],wheels={})
    cfg.update(override or {})
    rows=plan(d)
    src=analyze_emitters(None,d,g.blob,cfg,rows)
    lamps,regions=src["lamps"],src["regions"]
    mapping=bindings(lamps,rows,bones,regions)
    rig=SimpleNamespace(joints={},selected={},fixed_glass={},panes={},static_vertices={})
    bound,signals=surfaces(d,cfg,dict(automotive=rows,materials=list(d["materials"])),src["all_emitters"],
                           regions,mapping,src["rear"],src["manual"],{},bones,rig,pair.damage)
    matrix=np.eye(4)
    records=layout(d,cfg,lamps,regions,mapping,bones,matrix,src["bounds"],
                   emitters=src["all_emitters"],switches=signals)
    points,owners,_=compile_layout(records,cfg,matrix,lamps)
    supported = headlamp_lenses.fitted if variant=="low" else lc._neutral_sources
    accepted = (supported(signals,points,owners,cfg) if variant=="low"
                else supported(signals,owners,points,cfg))
    return points,owners,signals,bound,accepted


class SplitFront(unittest.TestCase):
    def test_fragment_boundaries_do_not_disable_neutral_day_or_dual_beam_optics(self):
        for tagged in (True,False):
            for role in ("low","daytime"):
                with self.subTest(role=role, tagged=tagged):
                    base,_,single,_,ok=front_lenses(split=False,tagged=tagged,variant=role)
                    self.assertTrue(ok)
                    self.assertEqual(len(single),2)
                    points,owners,signals,bound,ok=front_lenses(tagged=tagged,variant=role)
                    self.assertEqual(len(signals),4)
                    self.assertEqual(sum(map(len,bound.values())),12)
                    self.assertEqual(set(base),set(points))
                    for joint,pos in base.items():
                        np.testing.assert_allclose(points[joint],pos,atol=1.e-6)
                    self.assertTrue(ok)
                    for name,group in owners.members.items():
                        self.assertEqual(len(group),2)
                        self.assertIn(owners[name],group)
                        self.assertTrue(all(signals[k]["joint"]==name for k in group))

    def test_disconnected_lenses_independent_beams_and_operator_edits_are_preserved(self):
        for role in ("low","daytime"):
            self.assertFalse(front_lenses(variant=role,gap=True)[-1])
        self.assertFalse(front_lenses(independent=True)[-1])
        xyz=[-.69,.73,-1.89]
        for joint,role in (("headlight_l","low"),("drlight_lf","daytime")):
            points,_,_,_,ok=front_lenses(variant=role,override={"light_positions":{"joint:"+joint:xyz}})
            self.assertFalse(ok)
            np.testing.assert_allclose(points[joint],[xyz[0],-xyz[2],xyz[1]])


class AssemblyOrigins(unittest.TestCase):
    def test_partition_and_order_do_not_change_area_weighted_projection(self):
        for tagged in (True,False):
            for name in ("indicator","low","tail","brake","reverse"):
                whole,_,_ = assembled(name,fragments=False,tagged=tagged)
                for swap in (True, False):
                    with self.subTest(role=name,tagged=tagged,swap=swap):
                        p,origin,owners = assembled(name,swap=swap,tagged=tagged)
                        np.testing.assert_allclose(p,whole,atol=1e-6)
                        self.assertEqual(origin,"Detected geometry")
                        self.assertFalse(owners.unfitted & {k for k in owners if k.startswith("indicator_")})

    def test_array_scale_translation_and_order(self):
        base,_,_=assembled(islands=True,fragments=False)
        for size,x in ((1.,0.),(100.,34.),(.01,-.05)):
            p,origin,_=assembled(islands=True,scale=size,offset=x,swap=True)
            np.testing.assert_allclose(p,base,atol=1e-6)
            self.assertEqual(origin,"Detected geometry")

    def test_translated_array_is_a_multiset_of_triangles(self):
        for tagged in (True,False):
            expected,_,_=assembled(reorder=lambda arr:arr,tagged=tagged)
            for order in ([3,4,5,0,1,2], [1,2,0,4,5,3], [5,4,3,2,1,0]):
                with self.subTest(order=order,tagged=tagged):
                    pos,origin,_=assembled(reorder=lambda arr:arr[order],tagged=tagged)
                    self.assertEqual(origin,"Detected geometry")
                    np.testing.assert_allclose(pos,expected,atol=1.e-6)
        # Replacing a diagonal changes the triangles despite the same hull,
        # area, centroid, surface normal and set of vertex positions.
        self.assertEqual(assembled(reorder=lambda arr:arr[[0,1,5,1,2,5]])[1],"Fitted donor")

    def test_static_siblings_can_share_one_physical_source(self):
        for opts in ({},dict(islands=True),dict(reorder=lambda arr:arr[::-1])):
            for tagged in (True,False):
                with self.subTest(tagged=tagged,opts=opts):
                    pos,origin,_=assembled(sibling=True,tagged=tagged,**opts)
                    self.assertEqual(origin,"Detected geometry")
                    target=assembled(tagged=tagged,**opts)[0]
                    np.testing.assert_allclose(pos,target,atol=1.e-6)

    def test_subassembly_keeps_only_the_switch_members_of_one_node(self):
        # The second draw is a genuine sibling on the same mechanical
        # carrier but has its own electrical signal. Its chip cannot be
        # silently added to the first projector's proven membership.
        import emitter_groups as groups
        chips = {"2:0:0":None, "2:1:0":None, "3:0:0":None}
        entries = {k:dict(role="indicator",side="left",yaw=0.,material=2)
                   for k in chips}
        a,b,c,d = np.asarray([(-.8,.6,-1.9),(-.7,.6,-1.9),(-.7,.7,-1.9),(-.8,.7,-1.9)])
        for k,t in zip(chips, ([a,b,c],[a,c,d],np.array([a,b,d])+[0.,-.25,0.])):
            chips[k] = (np.array([t]),1.,np.mean(t,axis=0))
        groups.mark(entries,dict.fromkeys(chips,list(chips)),chips)
        main = "indicator_lf"
        switches = {k:dict(mode="switch",slot=3,channel=5,role="indicator",requested=main,
                           joint=main if k.startswith("2:") else "indicator_lf1") for k in entries}
        for k in entries:
            entries[k].update(position=chips[k][-1],confidence="high")
        bones=[dict(name="chassis",index=0,parent=None,pivot=[0.,0.,0.]),
               dict(name=main,index=1,parent=0,pivot=[-.92,1.35,1.])]
        doc=dict(nodes=[],scenes=[dict(nodes=[])])
        cfg=dict(orientation=[0.,0.,0.,1.])
        records=layout(doc,cfg,{}, {}, {},bones,np.eye(4),([-1.,0.,-2.],[1.,1.,2.]),
                       emitters=entries,switches=switches)
        points,owners,_=compile_layout(records,cfg,np.eye(4))
        np.testing.assert_allclose(points[main],[-.75,1.9,.65])
        self.assertEqual(owners.members[main],("2:0:0","2:1:0"))

    def test_hinges_morphs_joints_and_independent_roots_stay_separate(self):
        for boundary in ("animated","skin","tag","morph","authored","moving","root"):
            with self.subTest(boundary=boundary):
                self.assertEqual(assembled(sibling=True,boundary=boundary)[1],"Fitted donor")

    def test_different_functions_or_remote_housings_do_not_merge(self):
        for opts in (dict(islands=True,distance=.40),dict(islands=True,depth=.01),
                     dict(islands=True,distance=.01),dict(separate=True),dict(control_change=True),dict(duplicate=True)):
            with self.subTest(opts=opts):
                _,origin,owners=assembled(**opts)
                self.assertEqual(origin,"Fitted donor")
                self.assertIn("indicator_lf",owners.unfitted)

    def test_manual_position_and_imported_joint_take_precedence(self):
        point=[-.765,.6,-1.8]
        for opts in (dict(pivot=point),dict(manual=point),dict(pivot=[-.7,.7,-1.85],manual=point)):
            p,origin,owners=assembled(**opts)
            self.assertNotIn("indicator_lf",owners.unfitted)
            np.testing.assert_allclose(p,[-.765,1.8,.6])
