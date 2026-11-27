"""Tests for format conversion."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from seas_image.core.gs import GhostscriptNotFoundError, probe
from seas_image.tools import convert

try:
    _GS = probe()
except GhostscriptNotFoundError:
    _GS = None

GS_AVAILABLE = _GS is not None


class ImageConvertTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _png(self, name="a.png", size=(300, 200)) -> Path:
        p = self.dir / name
        image = Image.new("RGBA", size, (10, 20, 30, 255))
        image.save(p, format="PNG")
        return p

    def test_png_to_jpg_flattens_alpha(self) -> None:
        src = self.dir / "trans.png"
        image = Image.new("RGBA", (120, 80), (0, 0, 0, 0))
        image.putpixel((60, 40), (255, 0, 0, 255))
        image.save(src, format="PNG")

        result = convert.convert_image(src, "jpg")
        self.assertEqual(result.status, convert.STATUS_DONE)
        out = Image.open(result.outputs[0])
        self.assertEqual(out.mode, "RGB", "JPEG output must have no alpha")
        self.assertEqual(out.getpixel((5, 5)), (255, 255, 255), "transparent -> white")

    def test_png_to_webp(self) -> None:
        src = self._png()
        result = convert.convert_image(src, "webp", quality=80)
        self.assertEqual(result.status, convert.STATUS_DONE)
        self.assertEqual(result.outputs[0].suffix, ".webp")
        with Image.open(result.outputs[0]) as im:
            self.assertEqual(im.size, (300, 200))

    def test_resize_caps_longest_side(self) -> None:
        src = self._png(size=(1000, 500))
        result = convert.convert_image(src, "png", max_px=400)
        with Image.open(result.outputs[0]) as im:
            self.assertEqual(im.size, (400, 200))

    def test_resize_never_upscales(self) -> None:
        src = self._png(size=(100, 50))
        result = convert.convert_image(src, "png", max_px=400)
        with Image.open(result.outputs[0]) as im:
            self.assertEqual(im.size, (100, 50))

    def test_image_to_pdf(self) -> None:
        src = self._png()
        result = convert.convert_image(src, "pdf")
        self.assertEqual(result.status, convert.STATUS_DONE)
        self.assertEqual(result.outputs[0].suffix, ".pdf")
        self.assertGreater(result.outputs[0].stat().st_size, 0)

    def test_never_overwrites(self) -> None:
        src = self._png()
        first = convert.convert_image(src, "webp")
        second = convert.convert_image(src, "webp")
        self.assertNotEqual(first.outputs[0], second.outputs[0])

    def test_unknown_target_skipped(self) -> None:
        src = self._png()
        result = convert.convert_image(src, "gif")
        self.assertEqual(result.status, convert.STATUS_SKIPPED)


class MergePdfTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_merge_two_images_into_one_pdf(self) -> None:
        paths = []
        for i, colour in enumerate([(255, 0, 0), (0, 0, 255)]):
            p = self.dir / f"p{i}.png"
            Image.new("RGB", (200, 100), colour).save(p, format="PNG")
            paths.append(p)
        result = convert.merge_images_to_pdf(paths, self.dir / "combined.pdf")
        self.assertEqual(result.status, convert.STATUS_DONE)
        self.assertTrue(result.outputs[0].exists())


@unittest.skipUnless(GS_AVAILABLE, "Ghostscript not available")
class PdfToPngTests(unittest.TestCase):
    def test_pdf_becomes_one_png_per_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = Image.new("RGB", (300, 200), (240, 240, 240))
            src = Path(tmp) / "doc.pdf"
            page.save(src, format="PDF", resolution=72.0)
            result = convert.convert_pdf_to_images(src, _GS, dpi=72)
            self.assertEqual(result.status, convert.STATUS_DONE)
            self.assertEqual(len(result.outputs), 1)
            self.assertEqual(result.outputs[0].suffix, ".png")


if __name__ == "__main__":
    unittest.main()
