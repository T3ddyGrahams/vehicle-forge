"""Environment consent, cache integrity, cancelled downloads, and camera fits."""
from concurrent.futures import CancelledError
from hashlib import sha256
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import numpy as np

from environment_library import PHOTOS, Probe, cached, fetch, location
from viewport_framing import fit_zoom, projection_extents
from viewport import ray_candidates


class ProbeCache(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name).resolve()
        self.data=b"daylight"
        self.item=Probe("example","test",len(self.data),sha256(self.data).hexdigest(),())
        self.allowed=patch.dict(PHOTOS, {"sample":self.item})
        self.allowed.start()
        self.addCleanup(self.allowed.stop)

    def transfer(self, data, cancel=lambda:False):
        opener=Mock()
        response=io.BytesIO(data)
        response.url=self.item.url
        opener.open.return_value=response
        with patch("urllib.request.build_opener",return_value=opener):
            return fetch(self.home,self.item,progress=Mock(),cancelled=cancel)

    def test_only_exact_workspace_copy_reused(self):
        path=location(self.home,self.item)
        with patch("urllib.request.build_opener",side_effect=AssertionError):
            self.assertIsNone(cached(self.home,self.item))
            self.assertFalse(path.parent.exists())
        self.assertEqual(self.transfer(self.data),path)
        with patch("urllib.request.build_opener",side_effect=AssertionError):
            self.assertEqual(fetch(self.home,self.item,progress=Mock(),cancelled=lambda:False),path)
            path.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                fetch(self.home,self.item,progress=Mock(),cancelled=lambda:False)
        self.assertEqual(path.read_bytes(),b"modified")

    def test_cancellation_truncation_or_mismatch_leave_no_partial_file(self):
        for result in (b"partial",b"modified",b"much-larger"):
            with self.assertRaises(ValueError):
                self.transfer(result)
        stopped=iter((False,True))
        with self.assertRaises(CancelledError):
            self.transfer(self.data,lambda:next(stopped))
        self.assertEqual(list(location(self.home,self.item).parent.iterdir()),[])

    def test_fit_protects_body_edges_and_exposure_on_narrow_and_wide_views(self):
        xyz=np.asarray([[1,0.,.5],[-1,-.9,1.],[.2,1.4,-1.],[3.,-4.,111.]],"f")
        parts=[(0,0,xyz,None,np.asarray([0,1,2]))]
        (tx,ty),extents=projection_extents(parts,0,0,True)
        projection=(xyz[:3,:2]+[tx,ty])*6/(6-xyz[:3,2:3])
        np.testing.assert_allclose(np.max(abs(projection),axis=0),extents,rtol=1.e-6)
        for width,height in ((455,637),(1184,734),(900,520)):
            a=width/height
            span=max(1.16,1.9/a)/fit_zoom(extents,width,height)
            normalized=abs(projection)/[span*a,span]
            self.assertLessEqual(normalized[:,0].max(),.93001)
            self.assertLessEqual(normalized[:,1].max(),.83001)

    def test_axis_parallel_rays_and_sorted_bounds(self):
        bounds=np.array([[[-1,-1,2],[1,1,3]], [[-2,-2,-1],[0,2,1]],
                         [[3,2,-1],[5,4,0]], [[0,0,-9],[1,1,-7]]],dtype="f")
        hits=ray_candidates(np.zeros(3),np.array([0.,0.,1.]),bounds)
        self.assertEqual([i for near,i in hits],[1,0])


if __name__=="__main__":
    unittest.main()
