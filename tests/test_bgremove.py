"""Tests for background removal post-processing (no model weights needed).

The heavy lifting in ``bgremove`` is the pure mask post-processing - those
functions run everywhere. The model itself is exercised only when the user
opts in via SEAS_IMAGE_MODEL_TESTS=1, since it may need a download.
"""

import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from seas_image.tools import bgremove


class SealInteriorTests(unittest.TestCase):
    def test_hollow_box_becomes_solid(self) -> None:
        """A ring of high alpha with low-alpha inside ends fully opaque."""
        alpha = np.zeros((60, 60), dtype=np.uint8)
        alpha[10:50, 10:50] = 20          # faint paper-inside-figure
        alpha[8:52, 8:12] = 255           # left line
        alpha[8:52, 48:52] = 255          # right line
        alpha[8:12, 8:52] = 255           # top line
        alpha[48:52, 8:52] = 255          # bottom line

        sealed = bgremove.seal_interior(alpha)
        self.assertEqual(int(sealed[30, 30]), 255, "interior must become opaque")
        self.assertEqual(int(sealed[0, 0]), 0, "outside stays transparent")
        self.assertEqual(int(sealed[59, 59]), 0)

    def test_preserves_soft_outer_edge(self) -> None:
        alpha = np.zeros((40, 40), dtype=np.uint8)
        alpha[5:35, 5:35] = 255
        alpha[4, 20] = 120                # antialiased edge pixel above the box
        alpha[35, 20] = 120               # and below

        sealed = bgremove.seal_interior(alpha)
        self.assertEqual(int(sealed[4, 20]), 120, "soft edge value must survive")
        self.assertEqual(int(sealed[20, 20]), 255)

    def test_outside_stays_untouched(self) -> None:
        rng = np.random.default_rng(1)
        alpha = (rng.random((50, 50)) * 40).astype(np.uint8)
        alpha[10:40, 10:40] = 255
        sealed = bgremove.seal_interior(alpha)
        outside_sealed = sealed.copy()
        outside_sealed[10:40, 10:40] = 0
        outside_before = alpha.copy()
        outside_before[10:40, 10:40] = 0
        np.testing.assert_array_equal(outside_sealed, outside_before)

    def test_rejects_empty(self) -> None:
        with self.assertRaises(ValueError):
            bgremove.seal_interior(np.zeros((0, 0), dtype=np.uint8))


class TrimTests(unittest.TestCase):
    def test_crops_to_content(self) -> None:
        image = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        image.putpixel((30, 20), (255, 0, 0, 255))
        image.putpixel((70, 60), (0, 255, 0, 255))
        trimmed = bgremove.trim_transparent(image)
        self.assertEqual(trimmed.size, (41, 41))
        self.assertEqual(trimmed.getpixel((0, 0))[:3], (255, 0, 0))

    def test_fully_transparent_is_returned_as_is(self) -> None:
        image = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
        trimmed = bgremove.trim_transparent(image)
        self.assertEqual(trimmed.size, (50, 50))


class FileHandlingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_unsupported_extension_skipped(self) -> None:
        p = self.dir / "movie.mp4"
        p.write_bytes(b"x")
        result = bgremove.bgremove_file(p)
        self.assertEqual(result.status, bgremove.STATUS_SKIPPED)

    def test_corrupt_image_errors_not_crashes(self) -> None:
        p = self.dir / "bad.png"
        p.write_bytes(b"not a png at all")
        result = bgremove.bgremove_file(p, model="u2net")
        # Without weights this errors on the model; with weights it errors on
        # the decode. Either way it must be a graceful STATUS_ERROR.
        self.assertIn(result.status, (bgremove.STATUS_ERROR, bgremove.STATUS_SKIPPED))


@unittest.skipUnless(os.environ.get("SEAS_IMAGE_MODEL_TESTS") == "1",
                     "model weights may need downloading; set SEAS_IMAGE_MODEL_TESTS=1")
class ModelTests(unittest.TestCase):
    def test_real_removal_on_synthetic_photo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "photo.png"
            image = Image.new("RGB", (320, 320), (30, 200, 90))
            for x in range(120, 200):
                for y in range(120, 200):
                    image.putpixel((x, y), (200, 30, 30))
            image.save(src, format="PNG")
            result = bgremove.bgremove_file(src, model="u2net")
            self.assertEqual(result.status, bgremove.STATUS_DONE)
            with Image.open(result.output) as out:
                self.assertEqual(out.mode, "RGBA")
                self.assertEqual(out.getpixel((5, 5))[3], 0, "background gone")


if __name__ == "__main__":
    unittest.main()
