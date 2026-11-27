"""Tests for the CLI parser (no heavy work)."""

import unittest

from seas_image import __version__
from seas_image.cli import build_parser


class ParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parser = build_parser()

    def test_version_flag(self) -> None:
        with self.assertRaises(SystemExit):
            self.parser.parse_args(["--version"])

    def test_compress_defaults(self) -> None:
        args = self.parser.parse_args(["compress", "a.jpg"])
        self.assertEqual(args.max_kb, 1000)
        self.assertEqual(args.total_kb, 0)
        self.assertFalse(args.no_skip_small)

    def test_compress_total_kb_switches_budget(self) -> None:
        args = self.parser.parse_args(["compress", "a.jpg", "--total-kb", "500"])
        self.assertEqual(args.total_kb, 500)

    def test_bgremove_model_choices(self) -> None:
        args = self.parser.parse_args(
            ["bgremove", "a.png", "--model", "isnet-anime", "--seal-interior"])
        self.assertEqual(args.model, "isnet-anime")
        self.assertTrue(args.seal_interior)

    def test_bgremove_rejects_unknown_model(self) -> None:
        with self.assertRaises(SystemExit):
            self.parser.parse_args(["bgremove", "a.png", "--model", "bogus"])

    def test_convert_target_choices(self) -> None:
        args = self.parser.parse_args(["convert", "a.png", "--to", "pdf",
                                       "--merge-pdf", "--max-px", "800"])
        self.assertEqual(args.to, "pdf")
        self.assertTrue(args.merge_pdf)
        self.assertEqual(args.max_px, 800)

    def test_command_required(self) -> None:
        with self.assertRaises(SystemExit):
            self.parser.parse_args([])

    def test_version_string(self) -> None:
        self.assertTrue(__version__)


if __name__ == "__main__":
    unittest.main()
