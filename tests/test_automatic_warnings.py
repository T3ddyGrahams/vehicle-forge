"""Automatic import findings must reflect both source evidence and the selected fit."""
from copy import deepcopy
import unittest

from fit_scene import auto_fit, inspect_scene, upgrade_automatic_hubs
from test_recovery import scene


def partial(scale=1):
    doc,data=scene(scale=scale)
    doc["nodes"][0]["children"]=[1,2,3,5]  # only front tires on the mirrored frame
    cfg=dict(orientation=[0,0,0,1],wheel_source="native",wheels={})
    old=auto_fit(doc,data,cfg)
    for side,x in (("l",.74),("r",-.74)):
        for part in ("wheel","hub","seat"):
            doc["nodes"][0]["children"].append(len(doc["nodes"]))
            seat=part=="seat"
            doc["nodes"].append(dict(name=part+"_"+side+("f" if seat else "r"),
                translation=[x*.5,.42,0] if seat else [x,.324,1.35]))
    return doc,data,cfg,old


class AutomaticWarnings(unittest.TestCase):
    def test_existing_estimate_matches_new_fit_without_choosing_another_wheel_source(self):
        for scale in (.001,1,1000):
            doc,data,cfg,old=partial(scale)
            fresh=auto_fit(doc,data,cfg)
            self.assertEqual(fresh["recovery_method"],"wheel and hub joints")
            self.assertEqual(set(fresh["anchor_only"]),{"lr","rr"})
            row=fresh["wheel_measurements"]["lr"]
            self.assertTrue(row["source_joint"])
            self.assertAlmostEqual(row["center"][2]/scale,1.35)
            self.assertEqual(inspect_scene(doc,data,cfg)["seats"]["left"]["position"][0],-.37*scale)
            cfg.update(old)
            cfg["seat_preview"]={"left":{"position":[-.3,.5,0],"confidence":"Manual"}}
            previous=deepcopy(cfg)
            self.assertTrue(upgrade_automatic_hubs(doc,data,cfg))
            self.assertEqual(cfg["wheels"],fresh["wheels"])
            self.assertEqual(cfg["seat_preview"],previous["seat_preview"])
            self.assertFalse(upgrade_automatic_hubs(doc,data,cfg))
            self.assertEqual(cfg["wheel_source"],"native")
            self.assertFalse(auto_fit(doc,data,dict(cfg,wheel_source="imported")))

    def test_existing_manual_or_modified_assignments_are_preserved(self):
        doc,data,cfg,old=partial()
        for case in ("manual","imported","anchor","mesh"):
            tested=deepcopy(dict(cfg,**old))
            if case=="manual":tested["import_mode"]="manual"
            if case=="imported":tested["wheel_source"]="imported"
            if case=="anchor":tested["wheels"]["rr"]["point"][2]+=.01
            if case=="mesh":tested["wheel_meshes"].append("user selected")
            before=deepcopy(tested)
            self.assertFalse(upgrade_automatic_hubs(doc,data,tested))
            self.assertEqual(tested,before)

    def test_absent_or_inconsistent_evidence_keeps_the_estimate(self):
        for problem in ("duplicate","offset","box","binding","nonfinite"):
            doc,data,cfg,old=partial()
            wheel,hub=doc["nodes"][-3:-1]
            if problem=="duplicate":
                doc["nodes"][0]["children"].append(len(doc["nodes"]))
                doc["nodes"].append(deepcopy(hub))
            if problem=="offset":hub["translation"][0]+=.2
            if problem=="box":wheel["extras"]=dict(discDimensions=[.3,1,.1])
            if problem=="nonfinite":wheel["extras"]=dict(discDimensions=[.3,.65,float("nan")])
            if problem=="binding":wheel["extras"]=dict(pivot=[0,0,0],sourceJoint=2,bindMatrix=[[0]*3+[1]]*3)
            self.assertEqual(auto_fit(doc,data,cfg)["recovery_method"],old["recovery_method"])

    def test_correlated_disc_box_sets_width_when_source_is_staggered(self):
        doc,data,cfg,_=partial()
        for n in doc["nodes"]:
            if n["name"].startswith("wheel_"):
                n["extras"]=dict(discDimensions=[.28,.65,.648])
        measured=auto_fit(doc,data,cfg)["wheel_measurements"]
        self.assertAlmostEqual(measured["lr"]["width"],.28)
        self.assertAlmostEqual(measured["rr"]["radius"],.324)
        self.assertNotEqual(measured["lf"]["width"],measured["lr"]["width"])

    def test_shared_high_beam_requires_an_imported_origin_and_verified_placement(self):
        from import_rules import verified_beams
        from vehicle_lighting import diagnostics
        low,high="headlight_l","headlight_hi_l"
        records={"a":(low,None,None,"Imported joint"),"b":(high,None,"a","Shared low beam")}
        positions={low:[1,2,3],high:[1,2,3]}
        shared=verified_beams(records,positions)
        self.assertEqual(shared,[high])
        notes=diagnostics({},rows=[],regions={},shared_beams=shared)
        self.assertFalse(any(n.startswith(high+":") for n in notes))
        self.assertTrue(any(n.startswith("headlight_hi_r:") for n in notes))
        self.assertFalse(verified_beams(records,dict(positions,headlight_hi_l=[1,2,4])))
        records["a"]=(low,None,None,"Fitted donor")
        self.assertFalse(verified_beams(records,positions))

    def test_channels_overrule_name_hints_only_for_fully_tagged_slots(self):
        from automotive import plan
        doc=dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="sample"),
                 materials=[dict(name="unnamed",emissiveFactor=[1,1,1])],
                 meshes=[dict(primitives=[dict(material=0,extras=dict(gta5LightChannel=7))])])
        def uncertain():
            return any("without a lamp hint" in note for note in plan(doc)[0]["notes"])
        self.assertFalse(uncertain())
        doc["meshes"][0]["primitives"].append(dict(material=0))
        self.assertTrue(uncertain())

    def test_lamp_cover_is_not_another_emitter_and_a_tie_still_warns(self):
        from vehicle_lighting import diagnostics
        lamp=dict(role="low",material=0,side="left")
        lamps={"0:0:0":lamp,"0:1:0":dict(lamp,material=1)}
        rows=[dict(role="light"),dict(role="glass")]
        def notes():
            return [x for x in diagnostics(lamps,rows=rows,regions=dict.fromkeys(lamps,[0,1,2]))
                    if x.startswith("headlight_l:")]
        self.assertEqual(notes(),[])
        lamps["0:2:0"]=dict(lamp)
        self.assertIn("multiple candidates",notes()[0])
        lamps["0:2:0"]["explicit"]=True
        self.assertEqual(notes(),[])
        lamps.pop("0:0:0")
        lamps.pop("0:2:0")
        self.assertIn("no candidate",notes()[0])

    def test_missing_constant_uses_linear_source_and_preserves_edit_identity(self):
        from gta5_surface import resolve_surfaces,resolve_neutral_albedo,unresolved_maps
        from light_assignments import fingerprint
        from material_edits import apply
        doc=dict(asset=dict(generator="Vehicle Forge"),extras=dict(sourceModel="sample"),
                 materials=[dict(name="solid",extras=dict(sourceShader="vehicle_mesh",
                    samplers=dict(diffusesampler="RGBA#8000ffff.dds"),
                    samplerBindings=dict(diffusesampler=dict(status="missing"))))])
        resolve_surfaces(doc)
        digest=fingerprint(doc,b"data")
        imported=deepcopy(doc["materials"][0])
        resolve_neutral_albedo(imported)
        for preview in (True,False):
            result=apply(doc,{},preview=preview)
            self.assertEqual(unresolved_maps(result,["RGBA#8000ffff.dds","unrelated"]),["unrelated"])
            mixed=deepcopy(result)
            meta=mixed["materials"][0]["extras"]
            meta["samplers"]["specsampler"]="RGBA#8000ffff.dds"
            meta["samplerBindings"]["specsampler"]=dict(status="missing")
            self.assertEqual(unresolved_maps(mixed,["RGBA#8000ffff.dds"]),["RGBA#8000ffff.dds"])
            generated=result["materials"][0]
            self.assertEqual(generated,imported)
            colour=generated["pbrMetallicRoughness"]["baseColorFactor"]
            self.assertAlmostEqual(colour[0],.21586050)
            self.assertEqual(colour[1:],[0.,1.,1.])
            edited=apply(doc,dict(material_edits={"0":dict(baseColorFactor=[1,1,1,1])}),preview=preview)
            self.assertEqual(edited["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"],[1]*4)
        self.assertEqual(fingerprint(doc,b"data"),digest)
        for status,token in (("ambiguous","rgba#8000ffff"),("missing","rgba#8000ff00"),("missing","dark_metal")):
            extra=doc["materials"][0]["extras"]
            extra["samplerBindings"]["diffusesampler"]["status"]=status
            extra["samplers"]["diffusesampler"]=token
            self.assertIs(apply(doc,{}),doc)

    def test_one_missing_map_keeps_all_uses_and_unrelated_issues(self):
        from test_import_rules import sample
        from import_rules import materials
        a=sample()
        a.doc.update(extras=dict(missingTextures=["trim_detail"]),materials=[
            dict(name="part",_gtaSurface=dict(missingSpecular="trim_detail"),
                 pbrMetallicRoughness=dict(baseColorFactor=[x,x,x,1])) for x in (0,1,1)])
        materials(a)
        messages=[i["cause"] for i in a.rows if i["severity"]=="Warning"]
        self.assertEqual(len([s for s in messages if "trim_detail" in s]),1)
        self.assertEqual(a.data["missingTextureUses"]["trim_detail"],{"specsampler":[0,1,2]})
        self.assertIn("near-black base factor",messages)

    def test_reduced_inputs_never_claim_to_have_found_a_source_image(self):
        from gta5_surface import texture_usage, replacement_inputs, unresolved_maps
        def slot(shader,sampler):
            return dict(extras=dict(sourceShader=shader, samplers={sampler:"shared"},
                        samplerBindings={sampler:{"status":"missing"}}),
                        pbrMetallicRoughness=dict(baseColorFactor=[1,1,1,.32],roughnessFactor=.2))
        glass=slot("vehicle_vehglass","diffusesampler")
        glass["alphaMode"]="BLEND"
        lamp=slot("vehicle_lightsemissive","specsampler")
        doc=dict(asset={"generator":"Vehicle Forge"},materials=[glass,lamp])
        uses,_,decoded=texture_usage(doc)
        self.assertNotIn("shared",decoded)
        self.assertEqual(len(replacement_inputs(doc,uses)["shared"]),2)
        self.assertEqual(unresolved_maps(doc,["shared"]),[])
        doc["materials"].append(slot("vehicle_mesh","diffusesampler"))
        self.assertEqual(unresolved_maps(doc,["shared"]),["shared"])
        self.assertEqual(glass["extras"]["samplerBindings"]["diffusesampler"]["status"],"missing")
        doc["materials"]=doc["materials"][:2]
        doc["asset"].clear()
        self.assertEqual(unresolved_maps(doc,["shared"]),["shared"])

    def test_only_confirmed_painted_rim_gets_coating_preserving_the_source_mask(self):
        from copy import deepcopy
        from gta5_surface import resolve_surfaces
        from automotive import plan
        base=dict(name="vehicle_tire",pbrMetallicRoughness=dict(metallicFactor=0,roughnessFactor=.65,
                  baseColorFactor=[.002,.002,.002,1.]),extras=dict(sourceShader="vehicle_tire",
                  vectors={"reflectivePower":{"x":"0.13"}},specularTexture={"index":0}))
        rim=deepcopy(base)
        rim["extras"]["resolvedPaint"]=dict(channel=3)
        custom=deepcopy(rim)
        custom["pbrMetallicRoughness"]["roughnessFactor"]=.87
        doc=dict(asset={"generator":"Vehicle Forge"},extras={"sourceModel":"example"},
                 materials=[base,rim,custom],textures=[{}],meshes=[])
        resolve_surfaces(doc)
        rubber,coated,user=plan(doc,{})
        self.assertEqual(rubber["role"],"rubber")
        self.assertLess(coated["roughness"],rubber["roughness"])
        self.assertEqual(coated["linear"],rubber["linear"])
        self.assertEqual(user["roughness"],.87)
        self.assertEqual(rim["_gtaSurface"]["map"],{"index":0})

    def test_source_paint_checks_the_real_colour_before_clearing_a_warning(self):
        from test_import_rules import sample
        from import_rules import materials
        from gta5_paint import resolve_paint
        for override in (True,False):
            a=sample()
            a.doc.update(asset=dict(generator="Vehicle Forge"),
                         extras=dict(sourceModel="x",colorVariations=[dict(indices=[0])]),
                         materials=[dict(name="colour",extras=dict(sourceShader="vehicle_paint1",
                                         paintSelector=dict(x=2,y=1,z=1)))])
            resolve_paint(a.doc)
            if override:
                a.doc["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"]=[0.,0.,0.,1.]
            materials(a)
            self.assertEqual(any("near-black" in i["cause"] for i in a.rows),override)
