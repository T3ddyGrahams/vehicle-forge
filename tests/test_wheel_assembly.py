"""Imported, retained and partially authored wheel components."""
import json
import unittest
from itertools import combinations

import numpy as np
from complex_drawable import parts, DRAWABLE_TIERS
from native_preflight import check_wheel_sections, WHEELS, ASSEMBLY
from startup_family import hash32, wheel_choices, replaced_wheel_parts
from wheel_assembly import classify, plan, select_components, validate_components, CORNERS, FAMILIES


class WheelAssembly(unittest.TestCase):
    def test_loose_hubs_and_nested_rotors_follow_separate_joints_in_every_tier(self):
        points = np.array([[0,.1,.1],[0,.3,.1],[0,.1,.3]],dtype="<f4")
        data = points.tobytes()
        doc = dict(nodes=[], meshes=[], materials=[{}, {}, {}], scenes=[dict(nodes=[])],
                   bufferViews=[dict(buffer=0,byteLength=len(data))],
                   accessors=[dict(bufferView=0,componentType=5126,count=3,type="VEC3")])
        for i in range(3):
            doc["meshes"].append(dict(primitives=[dict(attributes={"POSITION":0},material=i)]))
        config = dict(orientation=[0,0,0,1],wheels={},wheel_source="imported")
        ref = dict(wheel_mounts=[],drawable=dict(skeleton=[]))
        for i,c in enumerate(sorted(CORNERS)):
            x,z = (-1 if c[0]=="l" else 1),(-2 if c[1]=="f" else 2)
            center = [x,0,z]
            config["wheels"][c] = dict(node="wheel_"+c,point=[0,0,0])
            ref["wheel_mounts"].append(dict(bone="wheel_"+c,centre=[x,-z,0]))
            for component,joint in (("wheel",i),("caliper",i+4)):
                ref["drawable"]["skeleton"].append(dict(name=component+"_"+c,index=joint))
            doc["scenes"][0]["nodes"].extend((3*i,3*i+2))
            doc["nodes"].extend([dict(name="wheel_"+c,mesh=0,translation=center,children=[3*i+1]),
                                 dict(name="Brake_Disc",mesh=1),
                                 dict(name="hub_"+c,mesh=2,translation=center)])
        for _,grid in DRAWABLE_TIERS:
            emitted = list(parts(doc,data,config,ref,grid))
            self.assertEqual([(b,m) for *_,b,m in emitted],
                             [pair for i in range(4) for pair in ((i,0),(i,1),(i+4,2))])
            self.assertFalse(list(parts(doc,data,dict(config,wheel_source="native"),ref,grid)))
        # Missing one caliper retains the shared native caliper choice, while
        # the imported rotors still roll on all four corners.
        doc["scenes"][0]["nodes"].pop()
        assembly = plan(doc,data,config)
        self.assertEqual(set(assembly.components),{"rims","brakediscs"})
        self.assertEqual(set(assembly.bindings.values()),{"wheel"})
        self.assertEqual(len(assembly.bindings),8)

        self.assertIn("calipers",assembly.diagnostics["rr"]["missing"])
        self.assertIn("calipers",assembly.diagnostics["lf"]["retained"])
        self.assertNotIn("calipers",assembly.diagnostics["lf"]["missing"])
        self.assertIsNone(assembly.diagnostics["lf"]["primitives"][-1]["joint"])

    @staticmethod
    def wheel_scene():
        # Different front/rear scale and mirrored parenting. Simulate names
        # normalized by read_geometry_source for repeated sibling labels.
        doc = dict(nodes=[], meshes=[], scenes=[dict(nodes=[])],bufferViews=[],accessors=[])
        data = bytearray()
        for i,r in enumerate((.5,.4,.21,.24)):
            points = np.array([[-.05,-r,0],[.05,0,r],[.05,r,0]],dtype="<f4")
            doc["bufferViews"].append(dict(buffer=0,byteOffset=len(data),byteLength=points.nbytes))
            data.extend(points.tobytes())
            doc["accessors"].append(dict(bufferView=i,componentType=5126,count=3,type="VEC3"))
            doc["meshes"].append(dict(primitives=[dict(attributes={"POSITION":i},material=i)]))
        config = dict(orientation=[0,0,0,1],wheels={},wheel_source="imported")
        for i,c in enumerate(sorted(CORNERS)):
            j = len(doc["nodes"])
            config["wheels"][c] = dict(node="wheel_"+c,point=[0,0,0])
            scale = 2 if c[1]=="f" else 1
            side = -1 if c[0]=="r" else 1
            doc["scenes"][0]["nodes"].append(j)
            doc["nodes"].append(dict(name="wheel_"+c,children=list(range(j+1,j+5)),
                                     translation=[-side,0,1 if scale==1 else -1],
                                     scale=[side*scale,scale,scale]))
            for k,name in enumerate(("tyre","rim","Brake_Disc","caliper")):
                doc["nodes"].append(dict(name=name if not i else f"{name}__vf_{j+k+1}",mesh=k))
        return doc,data,config

    def test_visual_spin_uses_the_same_steered_corner_and_leaves_calipers_fixed(self):
        from wheel_assembly import bind_render_joints
        doc, data, config = self.wheel_scene()
        source = plan(doc,data,config)
        # Deliberately shuffled, sparse joints. Only one side has the optional spacer.
        names = [*sorted(ASSEMBLY), "hub_rr", "hub_rf", "spacer_wheel_rf"]
        bones = [dict(name=name, index=i+249) for i,name in enumerate(reversed(names))]
        visual = bind_render_joints(source,bones)
        self.assertEqual(source.components,visual.components)
        self.assertEqual(visual.render_joints,dict(lf="wheel_lf",lr="wheel_lr",
                                                   rf="spacer_wheel_rf",rr="hub_rr"))
        self.assertEqual(set(source.bindings.values()),{"wheel","caliper"})
        for c,corner in visual.diagnostics.items():
            for record in corner["primitives"]:
                expected = "caliper_"+c if "calipers" in record["families"] else visual.render_joints[c]
                self.assertEqual(record["joint"],expected)
                self.assertEqual(visual.bindings[record["node"],record["primitive"]]+"_"+c,expected)
        active = set(visual.render_joints.values()) | (ASSEMBLY-WHEELS)
        check_wheel_sections(active,"imported",FAMILIES,visual.render_joints)
        for damaged in (ASSEMBLY, active | {"wheel_rf"}, active - {"hub_rr"}):
            with self.assertRaises(ValueError):
                check_wheel_sections(damaged,"imported",FAMILIES,visual.render_joints)
        with self.assertRaises(ValueError):
            check_wheel_sections(active,"native")
        with self.assertRaises(ValueError):
            bind_render_joints(source,[b for b in bones if b["name"]!="hub_rr"])
        with self.assertRaises(ValueError):
            bind_render_joints(source,bones+[bones[0]])

    def test_diagnostics_follow_transform_and_original_family_at_each_corner(self):
        doc,data,config = self.wheel_scene()
        assembly = plan(doc,data,config)
        json.dumps(assembly.diagnostics,allow_nan=False)
        for corner,record in assembly.diagnostics.items():
            scale = 2 if corner[1]=="f" else 1
            self.assertFalse(record["missing"])
            self.assertFalse(record["retained"])
            self.assertAlmostEqual(record["wheel"]["width"],.1*scale)
            self.assertAlmostEqual(record["rimRadius"],.4*scale)
            self.assertAlmostEqual(record["families"]["brakediscs"]["diameter"],.42*scale)
            for i,part in enumerate(record["primitives"]):
                self.assertEqual(part["joint"],("caliper_" if i==3 else "wheel_")+corner)
                self.assertEqual(part["mirrored"],corner[0]=="r")
                np.testing.assert_allclose(np.asarray(part["parent"])@part["local"],part["world"])

    def test_reject_bad_corner_without_masking_it_with_larger_front_wheels(self):
        for part in (3,4):
            doc,data,config = self.wheel_scene()
            doc["nodes"][15+part]["scale"]=[1,2,2]
            with self.assertRaisesRegex(ValueError,"rr .* exceeds"):
                plan(doc,data,config)
        for transform,message in [({"scale":[1,0,1]},"transform"),({"translation":[1,0,0]},"Detached")]:
            doc,data,config = self.wheel_scene()
            doc["nodes"][-1].update(transform)
            with self.assertRaisesRegex(ValueError,message):
                plan(doc,data,config)

    def test_duplicate_draws_and_missing_anchors(self):
        doc,data,config = self.wheel_scene()
        doc["nodes"][0]["children"].append(1)
        with self.assertRaisesRegex(ValueError,"Duplicate wheel geometry at lf"):
            plan(doc,data,config)
        doc["nodes"].append(dict(doc["nodes"][1]))
        doc["nodes"][0]["children"][-1] = len(doc["nodes"])-1
        with self.assertRaisesRegex(ValueError,"Duplicate wheel geometry at lf"):
            plan(doc,data,config)
        doc["nodes"][0]["children"].pop()
        doc["scenes"][0]["nodes"].pop()
        with self.assertRaisesRegex(ValueError,"wheel anchor at rr"):
            plan(doc,data,config)

    def test_native_bounds_require_full_source_on_high_and_containment_on_lower_levels(self):
        from wheel_assembly import check_bounds, measurements
        points = np.array([[-.1,-.4,0],[.1,0,.4],[0,.4,0],[0,0,-.4]])
        part = measurements(points)
        center = np.array([1.,2.,3.])
        for _,grid in DRAWABLE_TIERS:
            check_bounds((0,0),part,points*.5,.5,center,grid)
            with self.assertRaisesRegex(ValueError,"bounds"):
                check_bounds((0,0),part,points*.6,.5,center,grid)
            # Same AABB but a corner of the box is outside the rotor diameter.
            wrong = points.copy()
            wrong[1,1] = .4
            with self.assertRaisesRegex(ValueError,"bounds"):
                check_bounds((0,0),part,wrong,1.,center,grid)
        check_bounds((0,0),part,points[1:],1.,center,.025)
        with self.assertRaisesRegex(ValueError,"bounds"):
            check_bounds((0,0),part,points[1:],1.,center,0)

    def test_readback_rejects_lost_primitive_and_wrong_native_vertex_owner(self):
        import os
        from pathlib import Path
        from unittest.mock import patch
        from complex_drawable import DrawableWriter, scene_instances
        from panels import word
        from reference_data import extract
        from reference_fragment import ReferenceFragment, PHYSICAL
        from vehicle_glass import is_glass
        from wheel_assembly import verify_native_wheels
        directory = os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not directory:
            self.skipTest("set FORGE_TEST_PHOENIX_DIR for native wheel checks")
        def reference(name):
            path = Path(directory)/name
            return path,extract(path)
        doc,data,config = self.wheel_scene()
        path,ref = reference("phoenix_mid.zft")
        fragment = ReferenceFragment(path)
        slot = next(i for i in range(100) if not is_glass(fragment.v,fragment.group,i))
        doc["materials"] = [{} for _ in range(slot+1)]
        for mesh in doc["meshes"]:
            mesh["primitives"][0]["material"] = slot
        writer = DrawableWriter(fragment,0)
        assembly = plan(doc,data,config)
        scale = scene_instances(doc,config,ref,placement_only=True)[1][1]
        with patch("reference_data.reference",side_effect=reference):
            writer.replace(doc,data,config,ref,0,assembly=assembly)
        def verify():
            return verify_native_wheels(writer,assembly,ref,scale,0)
        report = verify()
        for level in report.values():
            self.assertEqual(set(level),CORNERS)
            self.assertAlmostEqual(level["rr"]["families"]["brakediscs"]["radius"],
                                   .21*scale,places=5)
        geom,record = writer.section_sources.popitem()
        with self.assertRaisesRegex(ValueError,"Missing imported wheel"):
            verify()
        writer.section_sources[geom] = record
        vb = fragment.ptr(geom+8)
        offset = word(fragment.v,vb+24,"Q")-PHYSICAL
        fragment.p[offset+word(fragment.v,fragment.ptr(vb+64)+20*4,"I")] ^= 1
        with self.assertRaisesRegex(ValueError,"vertex binding"):
            verify()

    def test_unnamed_geometry_is_measured_relative_to_its_own_hub(self):
        def ring(r1,r2,width):
            return np.array([[x,r*np.cos(a),r*np.sin(a)] for x in (-width/2,width/2)
                             for r in (r1,r2) for a in np.arange(32)*np.pi/16])
        for scale in (.025,1,100):
            for side in (-1,1):
                for mesh,role in ((ring(.3,.55,.09),"brakediscs"),
                                  (ring(.77,1,.6),"tyres"),(ring(.09,.8,.42),"rims")):
                    points = mesh*[side,1,1]*scale
                    self.assertEqual(classify("wheel",points,scale),{role})
            self.assertEqual(classify("hub",ring(.21,.56,.11)*scale,scale),{"brakediscs"})
            for sign in (-1,1):
                face=sign*.33
                outer_hub=(ring(.21,.56,.06)+[face,0,0])*scale
                self.assertEqual(classify("hub",outer_hub,scale,outer_face=face*scale),{"rims"})
                self.assertEqual(classify("hub",outer_hub,scale,outer_face=-face*scale),{"brakediscs"})
                self.assertEqual(classify("brakediscs",outer_hub,scale,outer_face=face*scale),{"brakediscs"})
            self.assertEqual(classify("hub",(ring(.1,.2,.1)+[0,0,.4])*scale,scale),{"calipers"})

    def test_solid_disc_fan_requires_corroborating_caliper_geometry(self):
        for scale in (.01,1,100):
            for side in (-1,1):
                fan = np.array([[x,r*np.cos(a),r*np.sin(a)] for x in (-.02,.02)
                                for r in (0.,.53) for a in np.arange(32)*np.pi/16])
                points = (fan+[.1*side,0,0])*scale
                self.assertEqual(classify("wheel",points,scale),{"rims"})
                envelope = np.array([-.12,.12,.4,.6])*scale
                self.assertEqual(classify("wheel",points,scale,calipers=[envelope]),{"brakediscs"})
                for shift in ([.3,.3,0,0],[0,0,.2,.2]):
                    self.assertEqual(classify("wheel",points,scale,
                                             calipers=[envelope+np.array(shift)*scale]),{"rims"})

    def test_each_component_falls_back_independently(self):
        keys = dict(rims=hash32("rim_uni_70_sports_003"),tyres=hash32("tyre_muscle_002"),
                    brakediscs=hash32("brakedisc_std_001"),calipers=hash32("caliper_2pot_001"))
        stock = list(keys.values())+[hash32("unrelated")]
        families = wheel_choices({}, [(v,hash32(k)) for k,v in keys.items()])
        self.assertFalse(replaced_wheel_parts(stock,families,()))
        for count in range(1,5):
            for subset in combinations(keys,count):
                if not set(subset).intersection(("rims","tyres")):
                    continue
                roles = {(c,k):(c,{k}) for c in CORNERS for k in subset}
                assembly=select_components(roles)
                selected=validate_components(list(assembly.components))
                self.assertEqual(replaced_wheel_parts(stock,families,selected),
                                 {keys[k] for k in subset})
                self.assertEqual(len(assembly.bindings),4*len(subset))
        self.assertEqual(len(stock),5)

    def test_fixed_rear_carrier_outside_weighted_groups(self):
        # Actual fixed selection in the supported startup dataset. The
        # rear option lacks a weighted-group backlink and can appear first.
        fixed = [0x84d34f89,hash32("brakedisc_std_001"),hash32("caliper_2pot_001"),
                 hash32("tyre_muscle_002"),hash32("rim_uni_70_sports_003")]
        stock = fixed + [hash32("body")]
        records = list(zip(fixed,map(hash32,("calipers_rear","brakediscs","calipers","tyres","rims"))))
        choices = wheel_choices({hash32("calipers_rear"):{hash32("caliper_2pot_001_rear")}},records)
        for installed in (stock, list(reversed(stock))):
            self.assertEqual(replaced_wheel_parts(installed,choices,FAMILIES),set(fixed))
            self.assertEqual(replaced_wheel_parts(installed,choices,{"rims","calipers"}),
                             {fixed[0],fixed[2],fixed[4]})
            self.assertTrue(set(fixed[:3]).isdisjoint(
                replaced_wheel_parts(installed,choices,{"rims","tyres"})))
            self.assertFalse(replaced_wheel_parts(installed,choices,()))
        self.assertEqual(stock[:-1],fixed)

    def test_retained_brakes_fit_each_hub_without_resizing_imported_parts(self):
        from wheel_assembly import retained_brake_scales, WheelPlan
        bones, samples, radii = [], {}, {}
        for i,c in enumerate(sorted(CORNERS)):
            pivot = np.array([3*i,-1,2])
            bones.append(dict(name="wheel_"+c,index=i,pivot=pivot))
            for j,part in enumerate(("brakedisc","caliper"),1):
                bones.append(dict(name=part+"_"+c,index=10*j+i))
            samples[i]=(pivot+np.array([[0,0,r] for r in (.01,.27,.28,.39,.4)]),None)
            radii[c]=(.8,.56) if c[1]=="f" else (.6,.28)
            if c[1]=="f":
                bones.append(dict(name="brakedisc_guard_"+c,index=100+i))
        def fit(*args):
            return retained_brake_scales(WheelPlan(("rims","tyres",*args),{},radii),.5,samples,bones)
        self.assertFalse(fit("calipers","brakediscs"))
        discs = fit("calipers")
        calipers = fit("brakediscs")
        self.assertEqual(len(discs),6)
        self.assertEqual(len(calipers),4)
        self.assertEqual(fit(),{**discs,**calipers})
        for c in CORNERS:
            factor = 1 if c[1]=="f" else .5
            self.assertAlmostEqual(discs["brakedisc_"+c],factor)
            self.assertAlmostEqual(calipers["caliper_"+c],factor)

    def test_partial_rolling_set_uses_catalog_brakes_and_measured_clearance(self):
        from vehicle_fit import uses_donor_rolling_parts
        from wheel_assembly import retained_brake_scales, WheelPlan
        self.assertTrue(uses_donor_rolling_parts(None))
        self.assertFalse(uses_donor_rolling_parts(["tyres","rims"]))
        bones, samples, radii = [], {}, {}
        for i,c in enumerate(sorted(CORNERS)):
            bones.append(dict(name="wheel_"+c,index=i,pivot=np.zeros(3)))
            bones.append(dict(name="brakedisc_"+c,index=10+i))
            samples[i]=(np.array([[0,0,r] for r in (.2,.25,.39,.4)]),None)
            radii[c]=(.4,.25) if c[1]=="f" else (.3,.2)
        for imported,ratio in (("rims",.8),("tyres",.75)):
            plan = WheelPlan((imported,"calipers"),{},radii)
            self.assertTrue(uses_donor_rolling_parts(plan.components))
            scales = retained_brake_scales(plan,1.,samples,bones)
            self.assertEqual(set(scales),{"brakedisc_"+c for c in CORNERS})
            for c in CORNERS:
                self.assertAlmostEqual(scales["brakedisc_"+c],1. if c[1]=="f" else ratio)

    def test_discovered_group_and_conflict_rejection(self):
        groups = {hash32(k):{i,hash32("null")} for i,k in enumerate(sorted(FAMILIES),10)}
        families=wheel_choices(groups)
        self.assertEqual(replaced_wheel_parts(range(10,15),families,FAMILIES),set(range(10,14)))
        groups[hash32("unrelated")]={10}
        with self.assertRaisesRegex(ValueError,"Ambiguous"):
            wheel_choices(groups)

    def test_preflight_checks_rolling_and_stationary_sections(self):
        check_wheel_sections(ASSEMBLY,"imported",FAMILIES)
        check_wheel_sections(WHEELS,"imported",{"tyres"})
        for names,source,components in [(WHEELS,"imported",FAMILIES),(ASSEMBLY,"imported",{"rims"}),
                                       (["caliper_rf"],"native",None)]:
            with self.assertRaises(ValueError):
                check_wheel_sections(names,source,components)
        for invalid in [[], ["calipers"], ["tyres","tyres"], ["rims","chassis"],1,None]:
            with self.assertRaises(ValueError):
                validate_components(invalid)
