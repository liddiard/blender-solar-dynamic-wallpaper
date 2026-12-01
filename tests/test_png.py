"""Tests for PNG container parsing and shared handoff checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from png_checks import (
    PNG_BIT_DEPTH,
    PNG_COLOR_TYPE_RGB,
    check_png_header,
    require_png,
)
from png_util import png_header
from tests.support import png_bytes, write_png


class PngHeaderTest(unittest.TestCase):
    def test_reads_ihdr_fields(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "frame.png"
            path.write_bytes(png_bytes(width=123, height=45, bit_depth=16))
            header = png_header(path)
            self.assertEqual(header["width"], 123)
            self.assertEqual(header["height"], 45)
            self.assertEqual(header["bit_depth"], 16)
            self.assertEqual(header["color_type"], 2)
            self.assertFalse(header["has_iccp"])
            self.assertFalse(header["has_cicp"])

    def test_detects_iccp_chunk(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = write_png(Path(scratch) / "frame.png")
            self.assertTrue(png_header(path)["has_iccp"])

    def test_rejects_non_png(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "frame.png"
            path.write_bytes(b"not a png")
            with self.assertRaisesRegex(ValueError, "not a PNG"):
                png_header(path)

    def test_rejects_missing_ihdr(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "frame.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
            with self.assertRaisesRegex(ValueError, "no IHDR"):
                png_header(path)


class PngChecksTest(unittest.TestCase):
    def test_valid_header_passes_requested_checks(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = write_png(Path(scratch) / "frame.png")
            header = require_png(
                path,
                width=16,
                height=16,
                bit_depth=PNG_BIT_DEPTH,
                color_type=PNG_COLOR_TYPE_RGB,
                require_iccp=True,
            )
            self.assertEqual(header["width"], 16)

    def test_dimension_mismatch_is_rejected(self) -> None:
        header = png_header_from(width=16, height=16)
        with self.assertRaisesRegex(RuntimeError, "expected 32x32"):
            check_png_header(header, label="frame.png", width=32, height=32)

    def test_bit_depth_mismatch_is_rejected(self) -> None:
        header = png_header_from(bit_depth=8)
        with self.assertRaisesRegex(RuntimeError, "expected 16"):
            check_png_header(header, label="frame.png", bit_depth=16)

    def test_colour_type_mismatch_is_rejected(self) -> None:
        header = png_header_from(color_type=0)
        with self.assertRaisesRegex(RuntimeError, "expected 2"):
            check_png_header(header, label="frame.png", color_type=2)

    def test_missing_profile_is_rejected_when_required(self) -> None:
        header = png_header_from(iccp=False)
        with self.assertRaisesRegex(RuntimeError, "no ICC profile"):
            check_png_header(header, label="frame.png", require_iccp=True)

    def test_unrequested_checks_are_skipped(self) -> None:
        header = png_header_from(bit_depth=8, color_type=0, iccp=False)
        check_png_header(header, label="frame.png")


def png_header_from(
    *,
    width: int = 16,
    height: int = 16,
    bit_depth: int = 16,
    color_type: int = 2,
    iccp: bool = True,
) -> dict[str, object]:
    """Build a header mapping without touching disk."""
    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "has_iccp": iccp,
        "has_cicp": False,
    }


if __name__ == "__main__":
    unittest.main()
