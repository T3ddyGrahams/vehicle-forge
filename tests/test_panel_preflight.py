"""Read back synthetic Phoenix-style fragments without a local reference."""
from graphlib import TopologicalSorter
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import native_preflight as native
from metadata_control import hash32
from native_palette import section_masks
from panels import GROUPS, PARENTS
from position_buffer import encode_positions
from reference_fragment import PHYSICAL, VIRTUAL, append
from resource_packer import ResourcePacker


def fixture(*, second="bonnet_mesh", shift=0., stale=None):
    """Two active LODs, each with one section and a self-consistent joint mask."""
    v, p = bytearray(128), bytearray()
    def link(field, payload):
        pos = append(v, payload)
        struct.pack_into("<Q", v, field, VIRTUAL+pos)
        return pos

    draw = link(24, bytes(112))
    link(draw+16, bytes(32))  # Empty shader group for the lamp checks.
    sk = link(draw+24, bytes(112))
    parents = {**dict.fromkeys(native.REQUIRED,"chassis"), **PARENTS}
    names = list(TopologicalSorter({n:[a] if a else [] for n,a in parents.items()}).static_order())
    count = len(names)
    struct.pack_into("<H", v, sk+108, count)
    bones = link(sk+40, bytes(80*count))
    for j,name in enumerate(names):
        row = bones+80*j
        link(row+48, name.encode()+b"\0")
        if name == stale:
            struct.pack_into("<f", v, row+20, .125)
        struct.pack_into("<I", v, row+28, hash32(name))
        parent = names.index(parents[name]) if j else 65535
        struct.pack_into("<4H", v, row+70, parent,j,0,j)
    for field in (48,56):
        link(sk+field, struct.pack("<16f", *([1.,0.,0.,0.,0.]*3+[1.]))*count)

    groups = ["chassis"]
    for parent in groups:
        groups.extend(k for k,v in GROUPS.items() if v == parent)
    n = len(groups)
    struct.pack_into("<4H", v, 48, 1,1,n,n)
    table = link(32, bytes(n*112))
    children = link(40, bytes(n*80))
    for i,name in enumerate(groups):
        row = table+112*i
        parent = groups.index(GROUPS[name]) if i else 65535
        sub = [j for j,k in enumerate(groups) if GROUPS[k] == name]
        struct.pack_into("<I", v, row+8, hash32(name))
        struct.pack_into("<9H", v, row+16, names.index(name),0,sub[0] if sub else 65535,
                         parent,len(sub),i,i+1,i+1,i+1)
        struct.pack_into("<2H", v, children+80*i+72,i,i)

    for lod, joint in enumerate(("bonnet_mesh",second)):
        bone = names.index(joint)
        level = link(draw+80+8*lod, bytes(16))
        struct.pack_into("<HH", v, level+8, 1,1)
        model = link(link(level, bytes(8)), bytes(64))
        struct.pack_into("<HH", v, model+16, 1,1)
        struct.pack_into("<H", v, model+54, 1)
        link(model+32, bytes(2))
        v[model+49] = 0x31
        link(model+40, section_masks([bone],count,0x31))
        geom = link(link(model+8, bytes(8)), bytes(80))
        struct.pack_into("<H", v, geom+44, count)
        vb = link(geom+8, bytes(80))
        decl = link(vb+64, bytes(320))
        start = len(p)
        y = shift if lod else 0.
        quant, positions = encode_positions([(-1.,y,0.),(1.,y,0.),(0.,y+2.,.1)])
        p.extend(bytes(96)+quant+positions+bytes([bone]*3)+bytes(5))
        struct.pack_into("<I", p, start, 64 << 8)
        struct.pack_into("<I", p, start+32, 76 << 8)
        struct.pack_into("<I", v, vb+8, (len(p)-start)//4)
        struct.pack_into("<Q", v, vb+24, PHYSICAL+start)
        struct.pack_into("<I", v, decl+80, 152)
        from meshlet_buffer import encode_meshlets
        indices = encode_meshlets([(-1.,y,0.),(1.,y,0.),(0.,y+2.,.1)], [0,1,2])
        ib = link(link(geom+64, bytes(16)), bytes(80))
        struct.pack_into("<I", v, ib+8, len(indices)//4)
        struct.pack_into("<Q", v, ib+24, PHYSICAL+append(p, indices))
        v[decl+228] = 1
        struct.pack_into("<Q", v, decl+312, 3 << 10)
        bounds = struct.pack("<8f",-1.,y,0.,0.,1.,y+2.,.1,0.)
        link(model+24,bounds*2)
    append(v,b"")
    return ResourcePacker.stored_vehicle_fragment(v,p)


class PanelPreflightTests(unittest.TestCase):
    def test_stale_local_translation_with_consistent_inverse_bind(self):
        for name in ("door_droop_dside_f", "bonnet_mesh", "seat_dside_f", "steeringwheel"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "translation disagree for " + name):
                native.inspect_fragment(fixture(stale=name), panel_sections={"hood":[0]})

    def test_matching_both_lods(self):
        native.inspect_fragment(fixture(),panel_sections={"hood":[0]})

    def test_valid_mask_on_wrong_joint_in_second_lod(self):
        with self.assertRaisesRegex(ValueError,"LOD 1 section 0 for hood uses chassis"):
            native.inspect_fragment(fixture(second="chassis"),panel_sections={"hood":[0]})

    def test_moved_positions_and_matching_bounds_still_miss_hinge(self):
        with self.assertRaisesRegex(ValueError,"hood hinge"):
            native.inspect_fragment(fixture(shift=3.),panel_sections={"hood":[0]})

    def test_readback_uses_vertices_instead_of_trusting_the_bounds(self):
        raw = bytearray(fixture())
        graphics = 16 + (struct.unpack_from("<I",raw,8)[0] & ~15)
        struct.pack_into("<f",raw,graphics+96,3.)
        with self.assertRaisesRegex(ValueError,"Inconsistent bounds for hood"):
            native.inspect_fragment(raw,panel_sections={"hood":[0]})

    def test_missing_declaration(self):
        with self.assertRaisesRegex(ValueError,"Undeclared panel"):
            native.inspect_fragment(fixture())

    def test_tier_disagreement(self):
        sections = {"car"+suffix+".zft":{"hood":[0]} for suffix in ("","_mid","_hi")}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                native,"check_handling",return_value={"panelSections":sections}):
            root = Path(tmp)
            (root/"package.json").touch()
            for name in sections:
                (root/name).write_bytes(fixture())
            native.check_package(root,"car")
            sections["car_hi.zft"] = {"trunk":[0]}
            with self.assertRaisesRegex(ValueError,"roles across tiers"):
                native.check_package(root,"car")
            del sections["car_hi.zft"]
            with self.assertRaisesRegex(ValueError,"all three tiers"):
                native.check_package(root,"car")
