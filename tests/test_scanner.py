"""Tests for path collection and kind-splitting."""

import tempfile
import unittest
from pathlib import Path

from seas_image.core.scanner import collect_images, collect_pdfs, split_by_kind


def _make_tree(root: Path) -> dict[str, Path]:
    (root / "sub").mkdir(parents=True)
    files = {
        "photo.png": root / "photo.png",
        "photo.jpg": root / "photo.jpg",
        "scan.pdf": root / "scan.pdf",
        "nested.webp": root / "sub" / "nested.webp",
        "nested.pdf": root / "sub" / "nested.pdf",
        "movie.mp4": root / "movie.mp4",
    }
    for p in files.values():
        p.write_bytes(b"x")
    return files


class ScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.files = _make_tree(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_collect_images_from_folder_is_recursive_and_sorted(self) -> None:
        found = collect_images([self.root])
        names = [p.name for p in found]
        self.assertEqual(names, ["photo.jpg", "photo.png", "nested.webp"])

    def test_collect_pdfs_from_folder(self) -> None:
        found = collect_pdfs([self.root])
        # sorted by full path, so "root\scan.pdf" sorts before "root\sub\nested.pdf"
        self.assertEqual([p.name for p in found], ["scan.pdf", "nested.pdf"])

    def test_split_by_kind_reports_unsupported(self) -> None:
        images, pdfs, unsupported = split_by_kind([self.root])
        self.assertEqual(len(images), 3)
        self.assertEqual(len(pdfs), 2)
        self.assertEqual([p.name for p in unsupported], ["movie.mp4"])

    def test_duplicates_are_removed_case_insensitively(self) -> None:
        same = self.files["photo.png"]
        images = collect_images([same, same, str(same).upper()])
        self.assertEqual(len(images), 1)

    def test_missing_path_is_ignored(self) -> None:
        images = collect_images([self.root / "does-not-exist.png"])
        self.assertEqual(images, [])


if __name__ == "__main__":
    unittest.main()
