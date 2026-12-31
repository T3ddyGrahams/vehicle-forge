"""Glass attributes retain native pane identity and the independent sides."""
import struct
import unittest

import numpy as np

from glass_attributes import CHANNELS, Pane, normals, read_attributes, transferred
from vertex_attributes import normal_word


class GlassAttributes(unittest.TestCase):
    def test_empty_shatter_map_does_not_claim_breakable_glass(self):
        from vehicle_glass import breakable_record
        record = bytearray(112)
        struct.pack_into("<3H",record,72,1,1,0)
        self.assertFalse(breakable_record(record))
        struct.pack_into("<3H",record,72,23,10,87)
        self.assertTrue(breakable_record(record))

    def test_packed_frame_with_opposed_and_folded_normals(self):
        directions = np.array([[0,0,1],[.6,0,-.8],[0,-1,0],[0,0,-1]])
        packed = np.array([normal_word(d,317) for d in directions],dtype="<u4")
        np.testing.assert_allclose(normals(packed),directions,atol=.005)

    def test_two_skins_and_source_translation_never_interpolate_ids(self):
        xyz = np.array([[0,0,0],[0,0,0],[0,1,1],[0,1,1]],float)
        ns = np.array([[1,0,0],[-1,0,0]]*2,float)
        data = np.arange(48,dtype="u1").reshape(4,3,4)
        pane = Pane(np.eye(3)[:,1:],xyz,ns,data)
        order = [1,3,0,2]
        streams=transferred(pane,xyz[order]*[1,7,2]-12,ns[order])
        for i,k in enumerate(CHANNELS):
            self.assertEqual(streams[k],data[order,i,:].tobytes())

    def test_native_edges_cannot_supply_face_colours_or_hide_the_exterior(self):
        from glass_attributes import exterior_directions
        # The adjacent rim is nearer in the map. Its normals have a small
        # positive dot product with the sheet, as on roll-up windows.
        xy = np.array([[.2,0,0],[.8,0,0],[.8,1,0],[.2,1,0]],float)
        edge = np.array([[0,0,0],[1,1,0]], float)
        xyz = np.vstack((xy,xy,edge,edge))
        n = np.repeat([[0.,0.,1.]],len(xy),axis=0)
        ends = np.array([[-.995,0,.1],[.995,0,-.1]])
        ns = np.vstack((n,-n,ends,ends))
        data = np.arange(12*12,dtype="u1").reshape(-1,3,4)
        data[:,1,3] = [0]*4+[1]*4+[2,2,3,3]
        pane = Pane(np.eye(3)[:,:2],xyz,ns,data)
        streams = transferred(pane,np.vstack((edge,edge)),np.vstack((n[:2],-n[:2])))
        for i,k in enumerate(CHANNELS):
            self.assertEqual(streams[k], data[[0,2,4,6],i].tobytes())
        self.assertGreater(exterior_directions({31:pane})[31][2],0)
        # An unknown stream is not evidence for a new native side convention.
        data[-1,1,3] = 4
        self.assertEqual(exterior_directions({31:pane}), {})

    def test_steep_and_flat_panes_keep_both_sides_in_the_fitted_plane(self):
        # Inclination differs substantially from the donor partition.
        # A nearby curved sample on its inner side faces the fitted exterior.
        xy = np.array([[0.,0.,0.],[1,0,0],[1,1,0],[0,1,0]])
        n = np.repeat([[0.,0.,1.]],4,axis=0)
        ns = np.vstack((n,-n))
        ns[0] = [0,-.6,.8]
        ns[4] = -ns[0]
        data = np.arange(8*12,dtype="u1").reshape(-1,3,4)
        data[:,1,3] = [0]*4+[1]*4
        pane = Pane(np.eye(3)[:,:2],np.vstack((xy,xy)),ns,data)
        rotate = np.array([[1.,0.,0.],[0,.28,-.96],[0,.96,.28]])
        streams = transferred(pane,pane.positions@rotate+1,np.vstack((n,-n))@rotate)
        for i,k in enumerate(CHANNELS):
            self.assertEqual(streams[k],data[:,i].tobytes())

    def test_fixed_glass_uses_sided_accessory_streams_without_a_pane_id(self):
        from glass_attributes import fixed_streams
        # The same source can contain both sides of a roof and door inserts.
        pts = [(0.,0.,1.),(-.8,0.,.5),(.8,0.,.5), (0.,-2.,.4)]
        ns = [(0.,0.,1.),(-1.,0.,0.),(1.,0.,0.), (0.,-1.,0.)]
        records = fixed_streams(pts*2, np.vstack((ns,-np.asarray(ns))))
        self.assertEqual(records[1], bytes.fromhex("3fffffff")*8)
        self.assertEqual(records[12], bytes.fromhex("ffff0000")*4+bytes.fromhex("ffff0001")*4)
        self.assertEqual(records[13], bytes.fromhex("408000ff")*8)

    def test_native_fixed_glass_never_reuses_body_colour_or_claims_a_window(self):
        import os
        from pathlib import Path
        from complex_drawable import DrawableWriter
        from reference_fragment import PHYSICAL, ReferenceFragment
        from donor_profiles import TIERS
        from vehicle_glass import GLASS_SHADER, read_windows
        root = os.getenv("FORGE_TEST_PHOENIX_DIR")
        if not root:
            self.skipTest("local native vehicle references")
        for suffix in TIERS:
            with self.subTest(suffix=suffix):
                f = ReferenceFragment(Path(root)/("phoenix"+suffix+".zft"))
                before = read_windows(f.v)
                writer = DrawableWriter(f,0)
                pts = [(0,0,1),(1,0,1),(0,1,1)]
                geom,_ = writer.geometry(pts,[(0,0,1)]*3,{},[0,1,2],0,GLASS_SHADER)
                vb = f.ptr(geom+8)
                offset = struct.unpack_from("<Q",f.v,vb+24)[0]-PHYSICAL
                length = 4*struct.unpack_from("<I",f.v,vb+8)[0]
                data = read_attributes(f.v,f.p,f.ptr(vb+64),offset,length,3)
                expected = bytes.fromhex("3fffffff ffff0000 408000ff")
                self.assertEqual(data.tobytes(),expected*3)
                self.assertEqual(before,read_windows(f.v))

    def test_fixed_readback_rejects_carried_body_values_with_valid_offsets(self):
        from glass_attributes import fixed_streams
        data = fixed_streams([(1,0,0)]*2,[(1,0,0),(-1,0,0)])
        v,p = bytearray(320),bytearray(152)
        for i,(slot,ch) in enumerate(CHANNELS.items()):
            start = 128+8*i
            struct.pack_into("<I",p,4*slot,(start//2)<<8|0x26)
            struct.pack_into("<I",v,4*ch,start)
            v[208+ch],v[260+ch] = 4,28
            p[start:start+8] = data[slot]
        read_attributes(v,p,0,0,len(p),2,fixed=True)
        for i in (0,10,11,19):
            corrupt = p.copy()
            corrupt[128+i] ^= 0x80
            # The old revision could validate only stream declarations.
            read_attributes(v,corrupt,0,0,len(p),2)
            with self.assertRaisesRegex(ValueError,"fixed glass"):
                read_attributes(v,corrupt,0,0,len(p),2,fixed=True)

    def test_package_accepts_legacy_and_full_glass_revisions_only(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import native_preflight as native
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder/"package.json").touch()
            for suffix in ("","_mid","_hi"):
                (folder/("fixture"+suffix+".zft")).touch()
            rig = dict(version=1,panels={})
            manifest = dict(deformationRevision=1,nativeArticulation=rig)
            with patch.object(native,"check_handling",return_value=manifest), \
                    patch("reference_fragment.ReferenceFragment"), \
                    patch("deformation_lattice.Lattice.read"), \
                    patch.object(native,"inspect_fragment",return_value=([],[])) as inspect:
                native.check_package(folder,"fixture")
                self.assertFalse(inspect.call_args.kwargs["glass_streams"])
                for version in (1,2,3,4,5,6):
                    rig["glassStreams"] = version
                    inspect.reset_mock()
                    native.check_package(folder,"fixture")
                    self.assertEqual([x.kwargs["glass_streams"] for x in inspect.call_args_list],[version]*3)
                for version in (0,7,-1,True,2.,None):
                    rig["glassStreams"] = version
                    with self.assertRaisesRegex(ValueError,"Unsupported native pane streams"):
                        native.check_package(folder,"fixture")

    def test_outer_side_precedes_a_larger_interior_sheet(self):
        from glass_attributes import exterior_directions
        from vehicle_glass import opening_score
        triangle = np.array([[0,0,0],[1,0,0],[0,1,0]],float)
        ns = np.repeat([[0.,0.,1.]],3,axis=0)
        data = np.zeros((6,3,4),dtype="u1")
        data[3:,1,3] = 1
        pane = Pane(np.eye(3)[:,:2],np.vstack([triangle]*2),np.vstack([ns,-ns]),data)
        axis = exterior_directions({31:pane})[31]
        front = opening_score(triangle,ns,[0,1,2],axis)
        back = opening_score(triangle*1.1,-ns,[0,2,1],axis)
        self.assertGreater(front,back)
        self.assertGreater(opening_score(triangle,ns,[0,1,2],None),
                           opening_score(triangle*.5,-ns,[0,1,2],None))
        data[3:,1,3] = 0
        self.assertEqual(exterior_directions({31:pane}),{})

    def test_partial_child_cannot_be_reclaimed_by_a_single_tier_or_legacy_match(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from articulation import window_links
        from deformation_lattice import DamageMap
        from donor_sources import TIERS
        joints=[{"name":"chassis","parent":None},{"name":"window_lf","parent":0},
                {"name":"window_rf","parent":0},{"name":"windscreen","parent":0}]
        ref={"drawable":{"skeleton":joints}}
        real=bytearray(112)
        struct.pack_into("<3H",real,72,8,7,78)
        empty=bytearray(112)
        struct.pack_into("<3H",empty,72,1,1,0)
        groups={"window_lf":{"children":[2]},"window_rf":{"children":[3]},
                "windscreen":{"children":[4]}}
        maps=[{2:real,3:real,4:real},{2:real,3:empty},{2:real,3:real,4:real}]
        all_tiers=[(suffix,SimpleNamespace(v=bytes(256),draw=0),ref) for suffix in reversed(TIERS)]
        with patch("articulation.read_groups",return_value=groups), \
                patch("articulation.read_windows",side_effect=maps), \
                patch("deformation_lattice.Lattice.read",return_value=SimpleNamespace(bones=range(4))):
            damage=DamageMap.from_tiers(all_tiers)
            self.assertEqual(damage.windows,{(2,"window_lf")})
            for records in maps:
                self.assertEqual(window_links(None,joints,records,common=damage.windows),{2:"window_lf"})
                self.assertFalse(window_links(None,joints,records,common=frozenset()))
            self.assertEqual(len(window_links(None,joints,maps[0])),3)

    def test_omitted_channel_and_misdirected_header_are_invalid(self):
        v,p=bytearray(320),bytearray(152)
        for i,(slot,ch) in enumerate(CHANNELS.items()):
            start=128+8*i
            struct.pack_into("<I",p,4*slot,(start//2)<<8|0x26)
            struct.pack_into("<I",v,4*ch,start)
            v[208+ch]=4
            v[260+ch]=28
            p[start:start+8]=bytes([i]*8)
        row=read_attributes(v,p,0,0,len(p),2)
        self.assertEqual(row.shape,(2,3,4))
        self.assertEqual(row[1,2,:].tobytes(),bytes([2]*4))
        for at in (4*26,208+26,260+26):
            corrupt=v.copy()
            corrupt[at]^=1
            with self.assertRaisesRegex(ValueError,"pane vertex stream"):
                read_attributes(corrupt,p,0,0,len(p),2)
        with self.assertRaisesRegex(ValueError,"pane vertex stream"):
            read_attributes(v,p,0,0,len(p)-1,2)
