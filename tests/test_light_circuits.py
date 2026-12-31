"""Private physical lighting belongs to its own model and native controller."""
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import light_circuits as lc

SHARED = 37  # opaque synthetic group ID, unrelated to any stock catalogue


def lamp(name, kind=lc._SIGNAL, *, logical=None, offset=(0., 0., 0.)):
    tag = lc.hash32(name)
    signal = tag if logical is None else lc.hash32(logical)
    b = bytearray(64)
    struct.pack_into("<IIQI", b, 0, signal, tag, kind, 0x431e9e05)
    struct.pack_into("<3f", b, 48, *offset)
    return lc.Lamp(signal, tag, kind, 0x431e9e05, offset, bytes(b))


def example(*, mirror=False, combined=True):
    signals = tuple(lamp("indicator_"+side+end)
                    for side in "lr" for end in ("f1", "f2", "r"))
    daytime = tuple(lamp("drlight_"+side+"f", lc._DAYTIME) for side in "lr")
    mirrors = tuple(lamp("indicator_"+side+"m") for side in "lr")
    sets = {12: signals, 14: daytime, SHARED: mirrors}
    commands = {key: (lc._SIDE[side], tuple(v.logical for v in group))
                for key, side, group in [(21, "l", signals[:3]+mirrors[:1]+daytime[:int(combined)]),
                                         (22, "r", signals[3:]+mirrors[1:]+daytime[2-int(combined):])]}
    commands[23] = (lc._SHARED, tuple(p.logical for p in daytime))
    wiring = lc.Wiring(101, (12, 14)+((SHARED,) if mirror else ()), (21, 22, 23))
    index = lc.Index({lc.identity("unit"): (wiring,)}, sets, commands, {k: bytes(24) for k in sets},
                     shared_sets=frozenset({SHARED}))
    return index, wiring


def make_profile(index, active=("drlight_lf",), *, extra=None, edits=None, owners=None,
                  switches=None, positions=None):
    names = ["indicator_"+side+end for side in "lr" for end in ("f1", "f2", "r")]
    names += ["drlight_lf", "drlight_rf"]
    decisions = {n: dict(joint=n, mode="switch") for n in active}
    if extra:
        decisions.update({key: dict(joint=target, contact=key, mode="switch") for key, target in extra.items()})
    decisions.update(switches or {})
    with patch.object(lc, "catalogue", return_value=index):
        return lc.profile("unit", [dict(name=n) for n in names], decisions,
                          set(active) if positions is None else positions, owners or {}, edits or {})


class PhysicalCommands(unittest.TestCase):
    def test_independent_stop_pair_rejects_mixed_channels_and_incomplete_wiring(self):
        left,right=(lamp("brakelight_"+s,0x3941af2b67973bd3) for s in "lr")
        row=lc.Wiring(101,(12,),(21,22))
        stop=0x6d5bc0dc
        rules={21:(stop,(left.logical,right.logical)),22:(lc._SHARED,())}
        steps={(21,l.logical):(1<<16,) for l in (left,right)}
        index=lc.Index({lc.identity("unit"):(row,)},{12:(left,right)},rules,{},steps=steps)
        with patch.object(lc,"catalogue",return_value=index):
            self.assertTrue(lc.independent_stop_pair("unit"))
            with patch.dict(steps,{(21,right.logical):(2<<16,)}):
                self.assertFalse(lc.independent_stop_pair("unit"))
            with patch.dict(steps,{},clear=True):
                self.assertFalse(lc.independent_stop_pair("unit"))
            self.assertFalse(lc.independent_stop_pair("missing"))
            for extra in (lc._SIDE["r"],lc._SHARED,stop):
                rules[22]=(extra,(right.logical,))
                self.assertFalse(lc.independent_stop_pair("unit"))
            rules[22]=(lc._SHARED,())
            for group in ((left,), (left,right,left), (left,replace(right,logical=left.logical)),
                          (left,replace(right,kind=lc._DAYTIME)),(left,replace(right,variant=0))):
                index.sets[12]=group
                self.assertFalse(lc.independent_stop_pair("unit"))
        with patch.object(lc,"catalogue",side_effect=OSError):
            self.assertFalse(lc.independent_stop_pair("unit"))

    def test_only_same_side_same_function_with_proven_replacement(self):
        index, row = example()
        spec = make_profile(index)
        self.assertIsNotNone(spec)
        self.assertEqual(lc._changes(index, row, spec), (False, {
            12: {lc.hash32("indicator_lf1"), lc.hash32("indicator_lf2")}}))
        self.assertEqual(len(index.sets[12]), 6)
        self.assertIsNone(make_profile(index, positions=set()))
        self.assertIsNone(make_profile(index, active=("indicator_lr",)))

    def test_electrical_switch_alone_cannot_retire_a_source_on_a_fitted_donor(self):
        from emitter_layout import LampOwners
        index, row = example()
        owners = LampOwners()
        for name in ("drlight_lf", "indicator_lf2"):
            owners[name] = "joint:" + name
            owners.unfitted.add(name)
        self.assertIsNone(make_profile(index, owners=owners))
        owners.unfitted.remove("drlight_lf")
        spec = make_profile(index, ("drlight_lf", "indicator_lf2"), owners=owners)
        self.assertEqual(spec["protected"], ["indicator_lf2"])
        self.assertEqual(lc._changes(index,row,spec)[1], {12:{lc.hash32("indicator_lf1")}})

    def test_multiple_source_clusters_and_explicit_edits_win(self):
        index, row = example()
        spec = make_profile(index, ("drlight_lf", "indicator_lf2"))
        self.assertEqual(lc._changes(index, row, spec)[1], {12: {lc.hash32("indicator_lf1")}})
        for option in ("light_positions", "headlamp_aim", "inactive_lamp_edits"):
            spec = make_profile(index, edits={option: {"joint:indicator_lf1": []}})
            self.assertEqual(spec["protected"], ["indicator_lf1"])
            self.assertEqual(lc._changes(index, row, spec)[1], {12: {lc.hash32("indicator_lf2")}})
        self.assertIsNone(make_profile(index, owners={"indicator_lf2": "0:0:1"},
                                       switches={"lens": dict(requested="indicator_lf1", mode="unlit")}))

    def test_crossed_repeated_or_unwired_control_never_licenses_removal(self):
        self.assertIsNone(make_profile(example(combined=False)[0]))
        for side in ("r", "l"):
            idx, row = example()
            idx.controls[33] = (lc._SIDE[side], (lc.hash32("drlight_lf"),))
            idx.by_body[lc.identity("unit")] = (replace(row, rules=row.rules + (33,)),)
            self.assertIsNone(make_profile(idx))
        idx, row = example()
        idx.sets[12] += (lamp("item", lc._DAYTIME),)
        self.assertIsNone(make_profile(idx))

    def test_only_retire_commands_the_new_lamp_can_reproduce(self):
        for command in (lc.POSITION_COMMAND,lc._SHARED,lc._AUX_COMMAND,0xf013):
            index, row = example()
            old = index.sets[12][0]
            key = 141
            index.controls[key] = (command,(old.logical,))
            revised = replace(row,rules=row.rules+(key,))
            index.by_body[lc.identity("unit")] = (revised,)
            spec = make_profile(index)
            self.assertNotIn(old.joint,lc._changes(index,revised,spec)[1].get(12,set()))

    def test_ordinary_and_combined_steps_are_checked_per_output(self):
        index,row = example()
        old = index.sets[12][0]
        other = index.sets[12][1]
        new = index.sets[14][0]
        for lamp in (old,other):
            index.steps[21,lamp.logical] = (6<<16,)
        for bad in ((),(0,), (7<<16,0), (1<<16,)):
            index.steps[21,new.logical] = bad
            self.assertIsNone(make_profile(index))
        index.steps[21,new.logical] = (7<<16,)
        self.assertEqual(lc._changes(index,row,make_profile(index))[1],
                         {12:{old.joint,other.joint}})
        index.steps[21,old.logical] = (6<<16,1<<16)
        self.assertEqual(lc._changes(index,row,make_profile(index))[1],{12:{other.joint}})

    def test_unique_body_and_complete_pools_required(self):
        idx, row = example()
        for candidate in ((), (None,), (row, row), (replace(row, sets=(13,)),),
                          (replace(row, rules=(42,)),), (replace(row, sets=(12,12)),),
                          (replace(row, rules=(22,22)),)):
            idx.by_body[lc.identity("unit")] = candidate
            self.assertIsNone(make_profile(idx))
            with self.assertRaises(ValueError):
                make_profile(idx, extra={"indicator_lm": "mirror_glass_l"})

    def test_select_only_symmetric_shared_sets_regardless_of_identifiers(self):
        original, row = example()
        bank = original.sets[SHARED]
        # The local equipment resembles the shared records but points elsewhere.
        for arbitrary in (0x173, 0x23456789, 0x9a8b7c6d):
            sets = {**original.sets, arbitrary:bank}
            headers = {**original.headers,arbitrary:bytes(24)}
            idx = replace(original, sets=sets, headers=headers, shared_sets=frozenset({arbitrary}))
            self.assertEqual(idx.mirror_set,arbitrary)
            self.assertEqual(idx.additions(row,"indicator_rm"),bank[1])
            profile=make_profile(idx,(),extra={"indicator_rm":"mirror_glass_r"})
            self.assertEqual(profile["mirrorSet"],arbitrary)
            with self.assertRaises(ValueError):
                lc._changes(original,row,profile)
            for shared in ((),(arbitrary,SHARED)):
                broken=replace(idx,shared_sets=frozenset(shared))
                self.assertIsNone(broken.additions(row,"indicator_lm"))
            for override in ((bank[0],), (*bank,bank[1]), (bank[0],replace(bank[1],kind=lc._DAYTIME)),
                             (bank[0],replace(bank[1],variant=77)),(bank[0],replace(bank[1],logical=1))):
                broken=replace(idx,sets={**sets,arbitrary:override})
                self.assertIsNone(broken.additions(row,"indicator_lm"))
            for change in (dict(mirrorBase=1),dict(mirrorBase=10),dict(mirrorBase=True),
                           dict(mirrorBase=9),dict(mirrorSet=0),dict(mirrorSet=True),
                           dict(added={}),dict(revision=10.)):
                with self.assertRaises(ValueError):
                    lc.validate({**profile,**change})
            with self.assertRaises(ValueError):
                lc._changes(idx,replace(row,sets=(*row.sets,arbitrary)),profile)

    def test_bank_already_supplied_and_full_pair_are_not_copied(self):
        idx, row=example(mirror=True)
        pair={"indicator_lm":"mirror_glass_l","indicator_rm":"mirror_glass_r"}
        profile=make_profile(idx,(),extra=pair)
        self.assertNotIn("mirrorSet",profile)
        self.assertEqual(lc._changes(idx,row,profile),(False,{}))
        idx,row=example()
        self.assertEqual(lc._changes(idx,row,make_profile(idx,(),extra=pair)),(True,{}))
        idx.controls[21]=(lc._SIDE["l"],idx.controls[21][1]+(lc.hash32("indicator_lm"),))
        self.assertIsNone(idx.additions(row,"indicator_lm"))

    def test_mirror_generated_only_for_known_side_and_matching_physical_set(self):
        idx, row = example()
        req = {"indicator_lm": "mirror_glass_l"}
        spec = make_profile(idx, (), extra=req)
        self.assertEqual(lc._changes(idx, row, spec), (True, {}))
        self.assertEqual(spec["added"], req)
        with patch.object(lc, "catalogue", return_value=idx):
            self.assertTrue(lc.can_supply("unit", "indicator_lm"))
            self.assertFalse(lc.can_supply("unit", "indicator_lm1"))
        idx.controls[21] = (lc._SIDE["r"],idx.controls[21][1])
        with self.assertRaises(ValueError):
            make_profile(idx, (), extra=req)
        idx, row = example(mirror=True)
        with self.assertRaises(ValueError):
            lc._changes(idx,row,spec)  # previous source is no longer missing
        old=dict(spec,revision=spec["mirrorBase"])
        del old["mirrorSet"],old["mirrorBase"]
        self.assertEqual(lc._changes(idx, row, old), (False, {}))
        idx.sets[14] += (lamp("unrelated", logical="indicator_lm"),)
        self.assertIsNone(idx.additions(row, "indicator_lm"))

    def test_explicit_mirror_lens_profile_requires_real_added_contacts(self):
        idx,row=example()
        normal=make_profile(idx,(),extra={"indicator_lm":"mirror_glass_l"})
        self.assertEqual((normal["revision"],normal["mirrorBase"]),(10,2))
        trial=make_profile(idx,(),switches={"lamp":dict(mode="switch",joint="mirror_glass_l",
                                                        contact="indicator_lm",lensLookup=True)})
        self.assertEqual(trial,dict(normal,mirrorBase=3,lensContacts=["indicator_lm"]))
        for profile in (normal,trial):
            legacy=dict(profile)
            legacy["revision"]=legacy.pop("mirrorBase")
            legacy.pop("mirrorSet")
            lc.validate(legacy)
        self.assertEqual(lc._changes(idx,row,normal),lc._changes(idx,row,trial))
        for value in (None,[],["indicator_rm"],["indicator_lm"]*2,["indicator_lm_glass"],[True]):
            with self.assertRaises(ValueError):
                lc.validate(dict(trial,lensContacts=value))
        with self.assertRaises(ValueError):
            lc.validate(dict(trial,revision=2))
        with self.assertRaises(ValueError):
            lc.validate(dict(normal,revision=3))

    def test_bad_contact_payload_and_inventory_fail_before_retarget(self):
        idx, row = example()
        spec = make_profile(idx, (), extra={"indicator_lm": "mirrorglass_l"})
        for bad in (dict(revision=True), dict(added={"indicator_lm":"mirrorglass_r"}),
                    dict(active=[]),dict(active=["indicator_lm"]*2),
                    dict(present=spec["present"]+["unrelated"]), dict(privateId=1)):
            with self.assertRaises(ValueError):
                lc.validate({**spec, **bad})
        with self.assertRaisesRegex(ValueError, "inventory"):
            lc.check_contacts(spec, [], b"", 0, None)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            make_profile(idx, (), extra=spec["added"],
                          switches={"again": dict(mode="switch", joint="mirrorglass_l",
                                                  contact="indicator_lm")})
        idx.sets[SHARED] = (lamp("indicator_lm", offset=(float("nan"),0.,0.)),)
        self.assertIsNone(idx.additions(row,"indicator_lm"))

def daytime_fixture(index):
    bones = [dict(name="root",parent=None)]
    # Intentionally reverse the numbering. Hierarchy supplies the side.
    pair = {"drlight_lf":"drlight_mf1","drlight_rf":"drlight_mf"}
    for primary,extra in pair.items():
        parent = len(bones)
        bones.append(dict(name="headlightcase_"+primary[-2:],parent=0))
        for name in (primary,extra):
            bones.append(dict(name=name,parent=parent))
            bones.append(dict(name=name+"_glass",parent=len(bones)-1))
    owners = dict(zip(pair,("a","b")))
    switches = {owner:dict(requested=n,joint=n,mode="switch",role="daytime")
                for n,owner in owners.items()}
    index.sets[14] += tuple(lamp(name,lc._DAYTIME) for name in pair.values())
    logical = tuple(p.logical for p in index.sets[14])
    index.controls[22] = (0xc6a2c4f2,logical)
    index.controls[23] = (0x3edd8f5c,logical)
    return [bones,switches,set(pair),owners,{}]


class DaytimeAttachments(unittest.TestCase):
    def setUp(self):
        self.idx,self.row=example()
        self.args=daytime_fixture(self.idx)
        self.left={"drlight_lf":"drlight_mf1"}

    def trial(self):
        with patch.object(lc,"catalogue",return_value=self.idx):
            return lc.profile("unit",*self.args,daytime_replacements=self.left)

    def test_secondary_contacts_require_both_daytime_paths_without_turns(self):
        bones=self.args[0]
        with patch.object(lc,"catalogue",return_value=self.idx):
            self.assertEqual(lc.secondary_daytime("unit",bones),{})
            self.idx.controls[24]=self.idx.controls[22]
            self.idx.controls[22]=(lc._SIDE["r"],(lc.hash32("drlight_rf"),))
            row=replace(self.row,rules=self.row.rules+(24,))
            self.idx.by_body[lc.identity("unit")]=(row,)
            self.assertEqual(lc.secondary_daytime("unit",bones),{})  # unverified optical family
            self.idx.sets[14]=tuple(replace(p,variant=0x08acb399) for p in self.idx.sets[14])
            self.assertEqual(lc.secondary_daytime("unit",bones),
                             {"drlight_lf":"drlight_mf1","drlight_rf":"drlight_mf"})
            self.assertEqual(lc.secondary_daytime("unit",bones[:-1]),{})
            self.idx.controls[22]=(lc._SIDE["r"],(lc.hash32("drlight_rf"),lc.hash32("drlight_mf")))
            self.assertEqual(lc.secondary_daytime("unit",bones),{})

    def test_explicit_and_unilateral_with_no_change_to_ordinary_profile(self):
        with patch.object(lc,"catalogue",return_value=self.idx):
            self.assertIsNone(lc.profile("unit",*self.args))
        spec=self.trial()
        self.assertEqual(lc._changes(self.idx,self.row,spec),
                         (False,{14:{lc.hash32("drlight_mf1")}}))
        layout=[(v["name"],v["parent"],None) for v in self.args[0]]
        self.assertIs(lc.check_contacts(spec,layout,b"",None,None),layout)
        for changes in ({"drlight_lf":"drlight_mf"},{"drlight_rf":"drlight_mf1"}):
            with self.assertRaisesRegex(ValueError,"hierarchy"):
                lc.check_contacts(dict(spec,daytimeReplacements=changes),layout,b"",None,None)
        for invalid in (None,[],{},{"drlight_lf":"drlight_rf"},{"drlight_lf":[]},
                        {"drlight_lf":"drlight_mf","drlight_rf":"drlight_mf"}):
            with self.assertRaises(ValueError):
                lc.validate(dict(spec,daytimeReplacements=invalid))
        with self.assertRaises(ValueError):
            lc.validate(dict(spec,revision=1))

    def test_no_removal_of_authored_shared_or_unpaired_lamps(self):
        bones,_,positions,owners,config=self.args
        for field in ("light_positions","headlamp_aim","inactive_lamp_edits"):
            config[field]={"joint:drlight_mf1":[]}
            with self.assertRaises(ValueError):
                self.trial()
            config.clear()
        positions.add("drlight_mf1")
        with self.assertRaises(ValueError):
            self.trial()
        positions.remove("drlight_mf1")
        with patch.dict(owners,drlight_lf="joint:drlight_lf"),self.assertRaises(ValueError):
            self.trial()
        for change in ({"parent":0},{"parent":6},{"name":"drlight_mm"}):
            with patch.dict(bones[4],**change),self.assertRaises(ValueError):
                self.trial()
        bones.append(dict(name="drlight_mf2",parent=1))
        with self.assertRaises(ValueError):
            self.trial()
        bones.pop()
        bones.pop()
        with self.assertRaises(ValueError):
            self.trial()

    def test_never_drop_different_projection_or_control(self):
        points=self.idx.sets[14]
        p=points[2]
        for revised in (replace(p,variant=0),replace(p,logical=24),replace(p,kind=lc._SIGNAL),
                        replace(p,offset=(.2,0.,0.))):
            self.idx.sets[14]=(*points[:2],revised,points[-1])
            with self.assertRaises(ValueError):
                self.trial()
        self.idx.sets[14]=points+(p,)
        with self.assertRaises(ValueError):
            self.trial()
        self.idx.sets[14]=points
        self.idx.controls[22]=(lc._SIDE["r"],(p.logical,))
        with self.assertRaises(ValueError):
            self.trial()


def steady_daytime(index):
    pair = {p.logical for p in index.sets[14]}
    levels = {lc.DAY_COMMAND:1,lc.POSITION_COMMAND:2,lc._SHARED:2,lc._AUX_COMMAND:0}
    for controller,(action,targets) in index.controls.items():
        if action in levels:
            for tag in pair.intersection(targets):
                index.steps[controller,tag] = (levels[action]<<16,)


def independent_front():
    sets = {12:tuple(lamp("indicator_"+side+end) for side in "lr" for end in "fr"),
            14:tuple(lamp("drlight_"+side+"f",lc._DAYTIME) for side in "lr")}
    layout = lc.Wiring(101,(12,14),(21,22,23,24))
    pair = tuple(p.logical for p in sets[14])
    commands = {23:(0xc6a2c4f2,pair),24:(0x3edd8f5c,pair)}
    rules = {}
    for i,side in enumerate("lr"):
        key = 21+i
        targets = tuple(p.logical for p in sets[12][2*i:2*i+2])+(pair[i],)
        commands[key] = (lc._SIDE[side],targets)
        header = bytearray(144)
        struct.pack_into("<I4xI",header,8,key,lc._SIDE[side])
        # Include opaque per-side settings. Never replace a complete rule
        # with another controller merely because some of its lamps match.
        struct.pack_into("<H",header,40,0x4980+i)
        items = tuple((struct.pack("<I4xII",n,1,1),lc._COMBINED if n in pair else lc._BLINK)
                      for n in targets)
        rules[key] = (bytes(header),items)
    index = lc.Index({lc.identity("unit"):(layout,)},sets,commands,{k:bytes(24) for k in sets},rules)
    kinds = {"drlight_lf":("daytime",14),"drlight_rf":("daytime",15),
             "indicator_lf":("indicator",5),"indicator_rf":("indicator",6)}
    owners = {name:f"{i}:0:0" for i,name in enumerate(kinds)}
    decisions = {owners[n]:dict(mode="switch",joint=n,requested=n,channel=c,role=r)
                 for n,(r,c) in kinds.items()}
    steady_daytime(index)
    return index,layout,([dict(name=n) for n in owners],decisions,set(owners),owners,{})


def daytime_optics(index):
    def typed(point,variant,rotation):
        raw = bytearray(point.record)
        struct.pack_into("<I",raw,16,variant)
        struct.pack_into("<4f",raw,32,*rotation)
        return replace(point,variant=variant,record=bytes(raw))
    source = index.sets[14]
    index.sets[14] = tuple(typed(p,lc._WARM_DRL,(.5,.5,.5,.5)) for p in source)
    index.sets[17] = tuple(typed(p,lc._WHITE_DRL,(0.,0.,0.,1.)) for p in source)


class OutlineSharing(unittest.TestCase):
    def setUp(self):
        self.idx,self.row,self.args = independent_front()
        daytime_optics(self.idx)
        _,self.switches,_,self.owners,self.cfg = self.args
        for side,turn in zip("lr",(21,22)):
            day,signal = "drlight_"+side+"f","indicator_"+side+"f"
            self.switches[self.owners[day]]["neutralDaytime"]=True
            self.idx.steps[turn,lc.hash32(day)]=(0,)
            self.idx.steps[turn,lc.hash32(signal)]=struct.unpack("<I",lc._BLINK)
        self.idx.sets[14]=self.idx.sets[17]
        self.expected={n:n for n in lc._DRL_CONTACTS}

    def resolve(self):
        with patch.object(lc,"catalogue",return_value=self.idx), \
                patch.object(lc,"resolve_installed",return_value=self.row):
            return lc.shared_daytime("unit",self.switches,self.cfg)

    def test_independent_signal_disables_only_its_own_daytime(self):
        self.assertEqual(self.resolve(),self.expected)
        for turn in (21,22):
            action,ids=self.idx.controls[turn]
            self.idx.controls[turn]=(action,ids[:-1])
        self.assertEqual(self.resolve(),self.expected)

    def test_unused_trim_is_distinct_from_a_second_physical_contact(self):
        points=self.idx.sets[14]
        self.idx.sets[14]=(*points,replace(points[0],joint=lc.hash32("optional_trim")))
        self.assertEqual(self.resolve(),{})
        with patch.object(lc,"catalogue",return_value=self.idx), \
                patch.object(lc,"resolve_installed",return_value=self.row):
            names=list(self.owners)
            self.assertEqual(lc.shared_daytime("unit",self.switches,self.cfg,joints=names),self.expected)
            names.append("optional_trim")
            self.assertEqual(lc.shared_daytime("unit",self.switches,self.cfg,joints=names),{})

    def test_preserve_colour_manual_ownership_and_mixed_circuits(self):
        for case in ("red","warm","combined","manual","duplicate","reversed","missing","indeterminate"):
            with self.subTest(case=case):
                self.setUp()
                signal=self.switches[self.owners["indicator_rf"]]
                if case=="red":self.switches[self.owners["drlight_lf"]].pop("neutralDaytime")
                if case=="warm":self.idx.sets[14]=tuple(replace(p,variant=lc._WARM_DRL) for p in self.idx.sets[14])
                if case=="combined":self.idx.steps[22,lc.hash32("drlight_rf")]=struct.unpack("<I",lc._COMBINED)
                if case=="manual":self.cfg.update(lighting={"changes":{"1:0:1":{}}})
                if case=="duplicate":self.switches["extra"]=signal
                if case=="reversed":signal.update(channel=5)
                if case=="missing":del self.switches[self.owners["indicator_lf"]]
                if case=="indeterminate":self.idx.steps.pop((22,lc.hash32("indicator_rf")))
                self.assertEqual(self.resolve(),{})


class NeutralDaytime(unittest.TestCase):
    def setUp(self):
        self.idx,self.row,self.args = independent_front()
        daytime_optics(self.idx)
        _,self.switches,_,self.owners,self.cfg = self.args
        for row in self.switches.values():
            if row["role"]=="daytime":
                row["neutralDaytime"] = True

    def plan(self):
        with patch.object(lc,"catalogue",return_value=self.idx):
            return lc.profile("unit",*self.args)

    def test_native_white_only_on_confirmed_independent_running_pair(self):
        result = self.plan()
        self.assertEqual((result["revision"],result["whiteDaytimeSet"]),(8,17))
        self.assertTrue(result["separateIndicators"])
        for bad in (dict(whiteDaytimeSet=0),dict(whiteDaytimeSet=True),dict(revision=7),
                    dict(separateIndicators=1),dict(active=["drlight_lf"])):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                lc.validate(dict(result,**bad))
        self.assertIsNone(lc._white_daytime(self.idx,self.row,False))

    def test_separate_and_recolour_only_with_intact_steady_inputs(self):
        left,right = [p.logical for p in self.idx.sets[14]]
        for code,sequence in ((24,()),(24,(0,)),(24,(7<<16,)),(24,(1<<16,0)),
                              (23,(1<<16,)),(23,(0,))):
            with self.subTest(rule=code,steps=sequence),patch.dict(self.idx.steps,{(code,right):sequence}):
                self.assertEqual(lc._separate_rules(self.idx,self.row),{})
                self.assertIsNone(lc._white_daytime(self.idx,self.row,True))
                result = self.plan() or {}
                self.assertNotIn("whiteDaytimeSet",result)
                self.assertFalse(result.get("separateIndicators"))
        # Identity of command names on both sides cannot prove that the day
        # input illuminates either surface or shares the same controller.
        with patch.dict(self.idx.steps,{(24,k):(0,) for k in (left,right)}):
            self.assertIsNone(lc._white_daytime(self.idx,self.row,True))
        other = replace(self.row,rules=self.row.rules+(26,))
        with patch.dict(self.idx.controls,{24:(lc.DAY_COMMAND,(left,)),26:(lc.DAY_COMMAND,(right,))}), \
                patch.dict(self.idx.steps,{(26,right):(1<<16,)}):
            self.assertIsNone(lc._white_daytime(self.idx,other,True))
            self.assertEqual(lc._separate_rules(self.idx,other),{})

    def test_colour_authoring_manual_and_shared_controls_are_protected(self):
        name = "drlight_lf"
        key = self.owners[name]
        for edit in (dict(import_mode="manual"),dict(lighting=dict(changes={key:{}})),
                     dict(lighting=dict(changes={key.rsplit(":",1)[0]:{}})),
                     dict(light_positions={"joint:"+name:[0,0,0]})):
            with self.subTest(edit=edit),patch.dict(self.cfg,edit):
                self.assertNotIn("whiteDaytimeSet",self.plan() or {})
        source = self.switches[key]
        for changes in (dict(neutralDaytime=False),dict(requested="foglight_l"),dict(mode="unlit"),
                        dict(sharedSwitch=True),dict(channel=15)):
            with self.subTest(changes=changes),patch.dict(source,changes):
                self.assertNotIn("whiteDaytimeSet",self.plan() or {})
        self.switches["8:2:0"]=dict(source,sharedSwitch=True,channel=None)
        self.assertEqual(self.plan()["whiteDaytimeSet"],17)
        del self.switches["8:2:0"]["neutralDaytime"]
        self.assertNotIn("whiteDaytimeSet",self.plan() or {})

    def test_unknown_asymmetric_ambiguous_and_aliased_optics_remain_unchanged(self):
        left,right = self.idx.sets[14]
        white = self.idx.sets[17]
        for sets in ({14:(left,)},{14:(left,left,right)},{14:(left,white[1])},
                     {14:(left,lamp("drlight_rf",lc._DAYTIME))},
                     {14:(left,replace(right,logical=left.logical))},
                     {17:white[:1]},{17:(white[0],replace(white[1],record=bytes(64)))},{18:white}):
            with self.subTest(sets=sets),patch.dict(self.idx.sets,sets):
                self.assertNotIn("whiteDaytimeSet",self.plan() or {})
        # A combined turn signal must keep its amber state without a proved split.
        del self.idx.turn_rules[21]
        self.assertNotIn("whiteDaytimeSet",self.plan() or {})


class DedicatedIndicators(unittest.TestCase):
    def test_only_distinct_automatic_source_channels(self):
        for bad in ("manual","override","missing","other","aliased","unlit","inferred","loose","shared"):
            index,row,args = independent_front()
            _,switches,placed,owners,config = args
            with self.subTest(bad=bad),patch.object(lc,"catalogue",return_value=index):
                self.assertIs(lc.profile("unit",*args)["separateIndicators"],True)
                a = owners["indicator_rf"]
                if bad=="manual": config["import_mode"]="manual"
                if bad=="override": config["lighting"]={"changes":{a:{}}}
                if bad=="missing": del switches[a]
                if bad=="other": switches[a]["channel"]=8
                if bad=="aliased": owners["drlight_rf"]=a
                if bad=="unlit": switches[a]["mode"]="unlit"
                if bad=="inferred": switches[a]["channel"]=None
                if bad=="loose": placed.remove("indicator_rf")
                if bad=="shared": switches[a]["sharedSwitch"]=True
                self.assertFalse((lc.profile("unit",*args) or {}).get("separateIndicators"))

    def test_keep_unknown_double_or_incomplete_trigger_paths(self):
        for bad in ("mixed","extra","missing","mode","shape","rear","double"):
            index,row,args = independent_front()
            with self.subTest(bad=bad):
                self.assertEqual(len(lc._separate_rules(index,row)),2)
                if bad=="mixed": index.controls[24]=(lc._SIDE["r"],index.controls[24][1])
                if bad=="extra": index.sets[14]+=index.sets[14][:1]
                if bad=="missing": index.controls[23]=(index.controls[23][0],())
                if bad=="mode":
                    h,items = index.turn_rules[21]
                    index.turn_rules[21] = h,items[:-1]+((items[-1][0],lc._BLINK),)
                if bad=="shape": index.turn_rules.clear()
                if bad=="rear": index.sets[12]=index.sets[12][1:]
                if bad=="double": index.controls[22]=(lc._SIDE["l"],index.controls[22][1])
                self.assertEqual(lc._separate_rules(index,row),{})

    def test_require_complete_front_inventory(self):
        index,row,args = independent_front()
        with patch.object(lc,"catalogue",return_value=index):
            profile = lc.profile("unit",*args)
        for override in (dict(separateIndicators=1),dict(active=profile["active"][1:]),dict(revision=1)):
            with self.assertRaises(ValueError):
                lc.validate(dict(profile,**override))


class PhysicalSideMarkers(unittest.TestCase):
    def setUp(self):
        self.pair = ["marker_ls2","marker_rs2"]
        self.bones = [dict(name="chassis",parent=None),dict(name="bumper_r",parent=0)]
        self.bones.extend(dict(name=n,parent=1) for n in self.pair)
        self.index, wiring = example()
        self.switches, self.owners = {}, {}
        turns = []
        for i,side in enumerate("lr"):
            for name,role in (("indicator_"+side+"r","indicator"),("taillight_"+side,"tail")):
                self.bones.append(dict(name=name,parent=1))
                key = f"{i}:{len(self.switches)}:0"
                self.switches[key] = dict(joint=name,requested=name,mode="switch",role=role)
                self.owners[name] = key
            turns.append(lamp("indicator_"+side+"r"))
        tails = tuple(lamp("taillight_"+s,lc._TAIL) for s in "lr")
        kind,variant = lc._REAR_MARKER
        markers = tuple(replace(lamp(n,kind),variant=variant) for n in self.pair)
        self.index.sets[12] = tuple(turns)
        self.index.sets[15] = markers+(lamp("marker_roof"),)
        self.index.sets[16] = tails
        self.index.controls[24] = (lc._MARKER_COMMAND,tuple(p.logical for p in markers))
        self.index.controls[25] = (lc._SHARED,tuple(p.logical for p in tails))
        self.row = replace(wiring,sets=wiring.sets+(15,16),rules=wiring.rules+(24,25))
        self.index.by_body[lc.identity("unit")] = (self.row,)

    def plan(self, **kw):
        opts = dict(positions=set(self.owners),free_markers=self.pair,config={})
        opts.update(kw)
        with patch.object(lc,"catalogue",return_value=self.index):
            return lc.profile("unit",self.bones,self.switches,owners=self.owners,**opts)

    def test_only_confirmed_side_sprites_selected_and_roof_retained(self):
        p = self.plan()
        self.assertEqual(p["revision"],6)
        self.assertEqual(p["rearMarkers"],self.pair)
        self.assertFalse(p["separateIndicators"])
        self.assertEqual(lc._changes(self.index,self.row,p),
                         (False,{15:{lc.hash32(n) for n in self.pair}}))
        self.assertEqual(len(self.index.sets[15]),3)
        layout = [(b["name"],b["parent"],None) for b in self.bones]
        self.assertIs(lc.check_contacts(p,layout,None,None,None),layout)

    def test_manual_unknown_and_still_used_markers_are_protected(self):
        self.assertIsNone(self.plan(free_markers=()))
        self.assertIsNone(self.plan(free_markers=self.pair[:1]))
        self.assertIsNone(self.plan(positions=set(self.owners)|{self.pair[0]}))
        for field in ("light_positions","headlamp_aim","inactive_lamp_edits"):
            self.assertIsNone(self.plan(config={field:{"joint:"+self.pair[1]:True}}))
        self.assertIsNone(self.plan(config={"lighting":{"changes":{"5:0:1":{"role":"tail"}}}}))
        self.assertIsNone(self.plan(config={"import_mode":"manual"}))
        self.switches["other"] = dict(mode="review",requested=self.pair[1])
        self.assertIsNone(self.plan())

    def test_never_drop_one_side_or_a_marker_on_moving_ancestry(self):
        p = self.plan()
        self.bones[0]["name"] = "boot"
        self.assertIsNone(self.plan())
        with self.assertRaises(ValueError):
            lc.check_contacts(p,[(b["name"],b["parent"],None) for b in self.bones],None,None,None)
        self.bones[0]["name"] = "chassis"
        self.bones[2]["parent"] = 0
        self.assertIsNone(self.plan())
        self.bones[3]["parent"] = 0
        self.assertEqual(self.plan(),p)
        self.bones.append(self.bones[3].copy())
        self.assertIsNone(self.plan())

    def test_recheck_physical_identity_and_controller_at_install(self):
        p = self.plan()
        initial = self.index.sets[15]
        a,b,extra = initial
        for items in ((a,extra), (a,b,b), (a,replace(b,logical=a.logical)), (a,replace(b,variant=2)),
                      (a,replace(b,kind=lc._SIGNAL)), (a,replace(b,offset=(.2,0.,0.)))):
            self.index.sets[15] = items
            self.assertIsNone(self.plan())
            with self.assertRaises(ValueError):
                lc._changes(self.index,self.row,p)
        self.index.sets[15] = initial
        for key in (21,22,24,25):
            before = self.index.controls[key]
            self.index.controls[key] = (0,before[1])
            self.assertIsNone(self.plan())
            with self.assertRaises(ValueError):
                lc._changes(self.index,self.row,p)
            self.index.controls[key] = before

    def test_explicit_revision_only_and_complete_source_signal_proof(self):
        p = self.plan()
        old = {k:v for k,v in p.items() if k not in ("rearMarkers","separateIndicators")}
        old["revision"] = 1
        self.assertEqual(lc._changes(self.index,self.row,old),(False,{}))
        for changes in (dict(revision=5),dict(rearMarkers=["marker_ls2","marker_rs"]),
                        dict(rearMarkers=self.pair[::-1]),dict(rearMarkers=["headlight_l","headlight_r"]),
                        dict(active=["indicator_lr"]),dict(separateIndicators=1)):
            with self.assertRaises(ValueError):
                lc.validate(dict(p,**changes))
        for name,key in self.owners.items():
            saved = self.switches[key]
            for change in (dict(role="review"),dict(mode="static"),dict(sharedSwitch=True)):
                self.switches[key] = dict(saved,**change)
                self.assertIsNone(self.plan())
            self.switches[key] = saved


class PrivateChain(unittest.TestCase):
    def setUp(self):
        self.idx, self.row = example()
        self.blocks = [(0, 0, 0x50000000)]*119
        self.data = bytearray(16384)
        for k, kind in ((42,lc._CIRCUIT),(54,lc._ARRAY),(63,lc._LAMP),(113,lc._SET),(119,lc._PART)):
            self.blocks[k-1] = (kind, 0, 0x50000000 + 128*k)
        self.part = bytearray(72)
        struct.pack_into("<II", self.part, 8, 201, lc._PRIMARY)
        self.list_of_ids(self.part, 48, (304, self.row.key, 305))
        wire = bytearray(80)
        struct.pack_into("<I", wire, 8, self.row.key)
        self.list_of_ids(wire, 16, self.row.sets)
        self.list_of_ids(wire, 48, self.row.rules)
        self.add(42, wire)
        self.add(119, self.part)
        self.stock = bytes(self.data)
        self.original = self.blocks.copy()
        self.spec = make_profile(self.idx, extra={"indicator_lm":"mirrorglass_l"})

    def add(self, i, data):
        kind, size, offset = self.blocks[i-1]
        start = lc.system(offset)+size
        self.data[start:start+len(data)] = data
        self.blocks[i-1] = (kind, size+len(data), offset)
        return (size<<20)|i

    def list_of_ids(self, item, at, ids):
        ref = self.add(54, lc._packed(ids))
        struct.pack_into("<IIQ", item, at, len(ids), len(ids), ref)

    def clone(self):
        part = bytearray(self.part)
        struct.pack_into("<I", part, 8, 202)
        def change(record, field, old, new):
            links = lc._ids(self.stock, self.original, record, field-8)
            self.list_of_ids(record, field-8, tuple(new if x==old else x for x in links))
        with patch.object(lc, "catalogue", return_value=self.idx):
            check = lc.link(self.stock, self.original, part, self.spec, "unit", None,
                            lambda x: x+1000, self.add, self.add, change)
        self.add(119, part)
        return check

    def test_fitted_insert_changes_only_its_private_optical_translation(self):
        delta=[-.125,.25,.0625]
        bank=self.idx.sets[self.idx.mirror_set]
        self.spec=make_profile(self.idx, switches={
            "optic":dict(mode="switch",joint="mirrorglass_l",contact="indicator_lm",emitterOffset=delta)})
        self.assertEqual(self.spec["revision"],11)
        for changes in (dict(emitterBase=11),dict(emitterBase=True),dict(emitterOffsets={}),
                        dict(emitterOffsets={"indicator_rm":delta}),
                        dict(emitterOffsets={"indicator_lm":[1,2,float("nan")]}),
                        dict(emitterOffsets={"indicator_lm":[0,0,float("inf")]}),
                        dict(emitterOffsets={"indicator_lm":[0,0,False]}),
                        dict(emitterOffsets={"indicator_lm":[0,0,30]})):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                lc.validate(dict(self.spec,**changes))
        check=self.clone()
        lc.verify(self.data,self.blocks,[check])
        linked=[rec for header,records in check[5].values() for rec in records
                if lc.u("I",rec,4)==lc.hash32("indicator_lm")]
        physical,=linked
        self.assertEqual(physical[:48],bank[0].record[:48])
        self.assertEqual(struct.unpack_from("<4f",physical,48),(*delta,delta[0]))
        self.assertEqual(self.idx.sets[self.idx.mirror_set],bank)
        self.assertNotIn(bank[1].record,linked)

    def test_partial_mirror_install_does_not_activate_sibling_or_third_contacts(self):
        # The imported model has one insert. The shared bank also contains a
        # second live side and an alias at an unrelated mechanical attachment.
        key=next(k for k,points in self.idx.sets.items()
                 if any(t.joint==lc.hash32("indicator_lm") for t in points))
        self.idx.sets[key]+=(lamp("reflector",logical="indicator_lm"),)
        self.spec=make_profile(self.idx, extra={"indicator_lm":"mirrorglass_l"})
        self.spec["present"]=sorted(self.spec["present"]+["indicator_rm"])
        self.spec["protected"]=["indicator_rm"]
        check=self.clone()
        lc.verify(self.data,self.blocks,[check])
        linked=[rec for code in check[4] for rec in
                (check[5][code][1] if code in check[5] else tuple(v.record for v in self.idx.sets[code]))]
        bank=self.idx.sets[key]
        active=[raw for raw in linked if raw in {pt.record for pt in bank}]
        self.assertEqual(active,[bank[0].record])
        self.assertNotIn(key,check[4])
        self.assertEqual(self.idx.sets[key],bank)
        self.assertEqual(lc._ids(self.data,self.blocks,check[3],48),self.row.rules)
        altered=bytearray(self.data)
        _,p=lc.address(lc.u("Q",check[5][check[4][-1]][0],32),self.blocks,64)
        altered[p+1]^=1
        with self.assertRaises(ValueError):
            lc.verify(altered,self.blocks,[check])

    def test_preserve_non_turn_physical_record_on_the_same_joint(self):
        extra = lamp("indicator_lf1",logical="auxiliary")
        self.idx.sets[12] += (extra,)
        self.idx.controls[23] = (lc.POSITION_COMMAND,(extra.logical,))
        check = self.clone()
        lc.verify(self.data,self.blocks,[check])
        self.assertEqual(check[5][1012][1],tuple(p.record for p in self.idx.sets[12][2:]))
        self.assertEqual(self.data[lc.system(self.blocks[63-1][2])+4*64:][:64],extra.record)

    def test_selective_clone_includes_shared_mirror_set_and_only_surviving_points(self):
        # Archived revision 2 must still yield exactly its original chain.
        self.spec["revision"]=self.spec.pop("mirrorBase")
        self.spec.pop("mirrorSet")
        self.assertEqual(self.spec["revision"],2)
        check = self.clone()
        lc.verify(self.data, self.blocks, [check])
        self.assertEqual(check[1], (304, 1101, 305))
        self.assertEqual(check[4], (1012, 14, SHARED))
        self.assertEqual(check[5][1012][1], tuple(p.record for p in self.idx.sets[12][2:]))
        self.assertEqual(lc._ids(self.data, self.blocks, check[3], 48), self.row.rules)
        for kind, size, addr in self.original:
            at = lc.system(addr)
            self.assertEqual(self.data[at:at+size], self.stock[at:at+size])
        for k, off in ((119, 72+56), (42, 80+48), (113, 24), (63, 23), (54, 28), (54, 32)):
            copy = bytearray(self.data)
            copy[lc.system(self.blocks[k-1][2])+off] ^= 1
            with self.subTest(pool=k), self.assertRaises(ValueError):
                lc.verify(copy, self.blocks, [check])

    def test_daytime_keeps_other_side_primary_and_all_control_records(self):
        args=daytime_fixture(self.idx)
        records=self.idx.sets[14]
        with patch.object(lc,"catalogue",return_value=self.idx):
            self.spec=lc.profile("unit",*args,daytime_replacements={"drlight_lf":"drlight_mf1"})
        check=self.clone()
        lc.verify(self.data,self.blocks,[check])
        self.assertEqual(check[4],(12,1014))
        self.assertEqual(check[5][1014][1],tuple(p.record for p in records if p!=records[2]))
        self.assertEqual(lc._ids(self.data,self.blocks,check[3],48),self.row.rules)
        self.assertEqual(self.idx.sets[14],records)

    def test_white_daytime_clones_only_two_variants_and_preserves_every_other_field(self):
        daytime_optics(self.idx)
        names = ("drlight_lf","drlight_rf")
        keys = tuple(lc.hash32(n) for n in names)
        self.idx.controls.update({21:(0x3edd8f5c,keys),22:(0xc6a2c4f2,keys)})
        steady_daytime(self.idx)
        # An alternative outlet of the same logical signal is not the fitted source.
        self.idx.sets[14]+=(lamp("other",lc._DAYTIME,logical=names[0]),)
        records = self.idx.sets[14]
        owners = {name:f"{i}:0:0" for i,name in enumerate(names)}
        decisions = {owners[n]:dict(mode="switch",joint=n,requested=n,channel=None,
                                   role="daytime",neutralDaytime=True) for n in names}
        with patch.object(lc,"catalogue",return_value=self.idx):
            self.spec = lc.profile("unit",[dict(name=n) for n in names],decisions,set(names),owners,{})
        self.assertEqual(self.spec["revision"],8)
        self.assertFalse(self.spec["separateIndicators"])
        check=self.clone()
        lc.verify(self.data,self.blocks,[check])
        self.assertEqual(check[4],(12,1014))
        self.assertEqual(check[6],self.row.rules)
        expected = tuple(p.record[:16]+struct.pack("<I",lc._WHITE_DRL)+p.record[20:]
                         for p in records[:2])+(records[2].record,)
        self.assertEqual(check[5][1014][1],expected)
        self.assertEqual(self.idx.sets[14],records)
        self.spec["whiteDaytimeSet"]=18
        with self.assertRaisesRegex(ValueError,"daytime light pair"):
            self.clone()

    def test_private_turn_commands_remap_every_nested_pointer(self):
        self.idx,self.row,args = independent_front()
        self.blocks.extend([(0,0,0x50000000)]*4)
        for k,kind in ((17,lc._STEP),(106,lc._CONTROL),(123,lc._BINDING)):
            self.blocks[k-1] = (kind,0,0x50000000+128*k)
        # Rebuild the parent rule array for this four-command fixture.
        wire = bytearray(80)
        struct.pack_into("<I",wire,8,self.row.key)
        self.list_of_ids(wire,16,self.row.sets)
        self.list_of_ids(wire,48,self.row.rules)
        start = lc.system(self.blocks[41][2])
        self.data[start:start+80]=wire
        self.original = self.blocks.copy()
        self.stock = bytes(self.data)
        with patch.object(lc,"catalogue",return_value=self.idx):
            self.spec=lc.profile("unit",*args)
        check=self.clone()
        lc.verify(self.data,self.blocks,[check])
        self.assertEqual(check[4],self.row.sets)
        self.assertEqual(check[6],(1021,1022,23,24))
        self.assertEqual(len(check[7]),2)
        for key,(record,items) in check[7].items():
            header,before=self.idx.turn_rules[key-1000]
            self.assertEqual(record[12:144],header[12:])
            self.assertEqual(items,before[:-1])
            self.assertTrue(all(step==lc._BLINK for _,step in items))
        for pool,offset in ((17,0),(17,8),(106,40),(106,144),(123,0),(123,8),(123,16)):
            copy=bytearray(self.data)
            copy[lc.system(self.blocks[pool-1][2])+offset]^=1
            with self.subTest(pool=pool,offset=offset),self.assertRaises(ValueError):
                lc.verify(copy,self.blocks,[check])

    def test_cannot_attach_to_a_secondary_part_or_unexpected_pool(self):
        struct.pack_into("<I", self.part, 12, 0)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.clone()
        self.original[62] = (lc._ARRAY, 0, 0x50000000)
        with self.assertRaisesRegex(ValueError, "pools"):
            self.clone()

    def test_short_trailing_or_mismatched_compressed_input_is_rejected(self):
        raw = bytes(range(255))*4
        packet = zlib.compress(raw)
        digest = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as work:
            archive = Path(work)/"input.bin"
            for data, n, size, pin in [(packet[:-1], len(packet), len(raw), digest),
                                       (packet+b".", len(packet)+1, len(raw), digest),
                                       (packet, len(packet), len(raw)-1, digest),
                                       (packet, len(packet), len(raw), "0"*64)]:
                archive.write_bytes(b"test"+data)
                with patch.object(lc, "_COMMON", (4,n,size,pin)), self.assertRaises(ValueError):
                    lc._common(archive)
            with patch.object(lc, "_COMMON", (4,len(packet),len(raw),digest)):
                self.assertEqual(lc._common(archive), raw)

    def test_reject_different_input_after_lookup(self):
        with patch.object(lc.title_data,"read_catalogue",return_value=b""), \
                patch.object(lc,"_common",return_value=b""), \
                patch.object(lc,"_index",return_value=self.idx), \
                patch.object(lc.title_data,"stamp",return_value=("input",2)):
            with self.assertRaisesRegex(ValueError, "changed"):
                lc._load("input",1)


@unittest.skipUnless(os.environ.get("FORGE_TEST_PACKS"), "needs the private local catalogue")
class VerifiedInputs(unittest.TestCase):
    def test_resolved_circuits_retain_verified_arrays(self):
        index = lc.catalogue(Path(os.environ["FORGE_TEST_PACKS"]))
        stock = lc.title_data.definitions(lc.title_data.read_catalogue(Path(os.environ["FORGE_TEST_PACKS"])))
        self.assertEqual(len(stock), 327)
        self.assertEqual(sum(index.resolve(name) is not None for name in stock), 293)
        self.assertEqual((len(index.sets),len(index.controls)),(956,270))
        for items in index.sets.values():
            self.assertTrue(all(len(item.record)==64 for item in items))
        self.assertEqual(len(index.headers),len(index.sets))
        split=[name for name in stock if index.resolve(name) and lc._separate_rules(index,index.resolve(name))]
        self.assertEqual(len(split),9)
        self.assertEqual(len(index.shared_sets),462)
        self.assertIn(index.mirror_set,index.shared_sets)
        self.assertTrue(any(v.kind==lc._SIGNAL for v in index.sets[index.mirror_set]))
