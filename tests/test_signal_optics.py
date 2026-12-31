"""Signal conversion from a measured UV island rather than the shared atlas."""
import hashlib
from io import BytesIO
import unittest

import numpy as np
from PIL import Image

from signal_optics import calibrated, profile


class SignalOpticsTests(unittest.TestCase):
    def setUp(self):
        pixel = np.arange(256, dtype=np.uint8)[None, :]
        zero = np.zeros_like(pixel)
        self.image = Image.fromarray(np.stack((pixel, zero, zero, 255 - pixel), axis=-1))
        self.output = BytesIO()
        self.image.save(self.output, "PNG")
        self.raw = self.output.getvalue()
        self.digest = hashlib.sha256(self.raw).hexdigest()

    def test_native_roles_keep_black_detail_alpha_and_target(self):
        for role, expected in (("indicator", .862), ("brake", .846), ("daytime", .886)):
            with self.subTest(role=role):
                token = profile(role, np.array([[112, 7, 0]], dtype=np.uint8), self.digest)
                image = np.asarray(calibrated(self.image, self.raw, token))[0]
                self.assertEqual(list(image[0]), [0, 0, 0, 255])
                self.assertEqual(list(image[-1]), [255, 255, 255, 0])
                np.testing.assert_array_equal(image[:, 3], np.asarray(self.image)[0,:,3])
                np.testing.assert_array_equal(image[:, 0], image[:, 2])
                self.assertTrue(np.all(np.diff(image[:,0].astype(int))>=0))
                self.assertAlmostEqual(((image[112,0]/255+.055)/1.055)**2.4, expected, delta=.005)
                self.assertGreater(len(np.unique(image[:,0])), 90)
                self.assertLess(image[112,0], image[172,0])

    def test_saturated_or_unproven_colours_and_replaced_source(self):
        for role in ("tail","brake","daytime","low","reverse","indicator","high","side"):
            with self.subTest(role=role):
                proof = profile(role, np.array([[255]*3],dtype=np.uint8), self.digest)
                np.testing.assert_array_equal(np.array(calibrated(self.image,self.raw,proof))[0,:,0],np.arange(256))
                with self.assertRaises(ValueError):
                    calibrated(self.image,b"not the source",proof)
                self.assertIsNone(profile(role,np.zeros((2,3),dtype=np.uint8),self.digest))
        self.assertIsNone(profile("paint",np.array([[255]*3],dtype=np.uint8),self.digest))
