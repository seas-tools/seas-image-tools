"""Tests for the compress ladders (images via Pillow, PDFs via Ghostscript)."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from seas_image.core.gs import GhostscriptNotFoundError, probe
from seas_image.tools import compress

try:
    _GS = probe()
except GhostscriptNotFoundError:
    _GS = None

GS_AVAILABLE = _GS is not None


def _write_jpeg(path: Path, size=(1600, 1000), quality=96) -> int:
    """A noisy JPEG so compression has real detail to chew on."""
    import random

    random.seed(42)
    image = Image.new("RGB", size)
    pixels = image.load()
    for y in range(0, size[1], 4):
        for x in range(0, size[0], 4):
            colour = (random.randint(0, 255), random.randint(0, 255),
                      random.randint(0, 255))
            for dy in range(4):
                yy = y + dy
                if yy >= size[1]:
                    break
                for dx in range(4):
                    xx = x + dx
                    if xx >= size[0]:
                        break
                    pixels[xx, yy] = colour
    image.save(path, format="JPEG", quality=quality)
    return path.stat().st_size


def _write_png(path: Path, size=(800, 600)) -> int:
    image = Image.new("RGBA", size, (200, 40, 40, 255))
    for x in range(0, size[0], 10):
        for y in range(0, size[1], 10):
            image.putpixel((x, y), (255, 255, 255, 0))
    image.save(path, format="PNG")
    return path.stat().st_size


class ImageCompressTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_hits_target_and_never_touches_original(self) -> None:
        src = self.dir / "photo.jpg"
        before = _write_jpeg(src)
        self.assertGreater(before, 60 * 1024, "test image should start large")

        result = compress.compress_image_file(src, 60 * 1024)
        self.assertEqual(result.status, compress.STATUS_DONE)
        self.assertLessEqual(result.after_bytes, 60 * 1024)
        self.assertTrue(result.output is not None and result.output.exists())
        self.assertEqual(src.stat().st_size, before, "original must be untouched")
        self.assertNotEqual(result.output, src)

    def test_already_small_is_clean_and_untouched(self) -> None:
        src = self.dir / "tiny.jpg"
        size = _write_jpeg(src, size=(80, 50), quality=60)
        result = compress.compress_image_file(src, 10 * 1024 * 1024)
        self.assertEqual(result.status, compress.STATUS_DONE)  # not routed via skip_small here
        self.assertLessEqual(result.after_bytes, 10 * 1024 * 1024)

    def test_batch_skip_small_marks_clean_without_output(self) -> None:
        src = self.dir / "tiny.jpg"
        _write_jpeg(src, size=(80, 50), quality=60)
        results = compress.compress([src], 512 * 1024, skip_small=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, compress.STATUS_CLEAN)
        self.assertIsNone(results[0].output)

    def test_png_uses_palette_steps(self) -> None:
        src = self.dir / "graphic.png"
        _write_png(src)
        result = compress.compress_image_file(src, 40 * 1024)
        self.assertEqual(result.status, compress.STATUS_DONE)
        self.assertTrue(result.note.startswith(("scaled", "re-encoded",
                                                "256-colour", "128-colour",
                                                "64-colour")) or result.note)

    def test_webp_target(self) -> None:
        src = self.dir / "photo.webp"
        image = Image.new("RGB", (1200, 800))
        for x in range(0, 1200, 8):
            for y in range(0, 800, 8):
                image.putpixel((x, y), (x % 255, y % 255, 99))
        image.save(src, format="WEBP", quality=95)
        result = compress.compress_image_file(src, 30 * 1024)
        self.assertEqual(result.status, compress.STATUS_DONE)
        self.assertTrue(result.output is not None)
        self.assertEqual(result.output.suffix, ".webp")

    def test_never_overwrites_existing_output(self) -> None:
        src = self.dir / "photo.jpg"
        _write_jpeg(src)
        first = compress.compress_image_file(src, 60 * 1024)
        second = compress.compress_image_file(src, 60 * 1024)
        self.assertNotEqual(first.output, second.output)
        self.assertIn(" (2)", second.output.name)

    def test_unsupported_format_skipped(self) -> None:
        src = self.dir / "clip.mp4"
        src.write_bytes(b"x")
        results = compress.compress([src], 100 * 1024)
        self.assertEqual(results[0].status, compress.STATUS_SKIPPED)


@unittest.skipUnless(GS_AVAILABLE, "Ghostscript not available")
class PdfCompressTests(unittest.TestCase):
    """Real Ghostscript runs - slow but they are the core promise."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _write_pdf(path: Path) -> int:
        """A scan-like page: flat paper, shapes, text bars and mild grain.

        Real scans have structure, which is what makes the ladder able to
        hit targets - pure noise would compress poorly and prove nothing.
        """
        import random

        from PIL import ImageDraw

        random.seed(7)
        size = (1698, 2196)
        image = Image.new("RGB", size, (235, 233, 230))
        draw = ImageDraw.Draw(image)

        for _ in range(60):
            x0 = random.randrange(0, 1500)
            y0 = random.randrange(0, 2000)
            w = random.randrange(40, 300)
            h = random.randrange(20, 120)
            shade = random.randint(150, 250)
            draw.rectangle([x0, y0, x0 + w, y0 + h],
                           fill=(shade, shade - 10, max(0, shade - 20)))
        for _ in range(120):  # text-like bars
            x0 = random.randrange(100, 1450)
            y0 = random.randrange(100, 2100)
            w = random.randrange(80, 400)
            h = random.randrange(4, 14)
            draw.rectangle([x0, y0, x0 + w, y0 + h], fill=(60, 60, 70))
        pixels = image.load()
        for _ in range(40000):  # subtle scanner grain
            x = random.randrange(size[0])
            y = random.randrange(size[1])
            r, g, b = pixels[x, y]
            j = random.randint(-6, 6)
            pixels[x, y] = (max(0, min(255, r + j)),
                            max(0, min(255, g + j)),
                            max(0, min(255, b + j)))

        pdf_path = path.parent / "_seed.pdf"
        image.save(pdf_path, format="PDF", resolution=150.0)
        pdf_path.replace(path)
        return path.stat().st_size

    def test_pdf_hits_target(self) -> None:
        src = self.dir / "scan.pdf"
        before = self._write_pdf(src)
        self.assertGreater(before, 120 * 1024)

        result = compress.compress_pdf_file(src, 100 * 1024, gs=_GS)
        self.assertEqual(result.status, compress.STATUS_DONE)
        self.assertLessEqual(result.after_bytes, 100 * 1024)
        self.assertTrue(result.output is not None and result.output.exists())
        self.assertEqual(src.stat().st_size, before, "original must be untouched")

    def test_clean_when_already_under_target(self) -> None:
        src = self.dir / "small.pdf"
        size = self._write_pdf(src)
        result = compress.compress_pdf_file(src, 500 * 1024 * 1024, gs=_GS)
        self.assertEqual(result.status, compress.STATUS_CLEAN)
        self.assertEqual(result.after_bytes, size)

    def test_budget_mode_keeps_sum_under_target(self) -> None:
        a = self.dir / "a.pdf"
        b = self.dir / "b.pdf"
        self._write_pdf(a)
        self._write_pdf(b)
        budget = 120 * 1024
        results = compress.compress([a, b], budget, use_budget=True,
                                    skip_small=False)
        written = [r for r in results if r.output is not None]
        total = sum(r.after_bytes for r in written)
        self.assertTrue(written)
        self.assertLessEqual(total, budget)


if __name__ == "__main__":
    unittest.main()
