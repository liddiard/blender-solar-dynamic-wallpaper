"""Tests for typed handoff helpers and PNG source selection."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from manifests import dither_source_dir, packaging_source_dir


class SourceSelectionTest(unittest.TestCase):
    def test_packaging_prefers_dithered_then_stars_then_grade(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run_dir = Path(scratch)
            (run_dir / "png").mkdir()
            self.assertEqual(packaging_source_dir(run_dir), run_dir / "png")
            (run_dir / "png-stars").mkdir()
            self.assertEqual(packaging_source_dir(run_dir), run_dir / "png-stars")
            (run_dir / "png-dithered").mkdir()
            self.assertEqual(packaging_source_dir(run_dir), run_dir / "png-dithered")

    def test_packaging_override_wins(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run_dir = Path(scratch) / "run"
            override = Path(scratch) / "custom"
            self.assertEqual(packaging_source_dir(run_dir, str(override)), override)

    def test_packaging_falls_back_to_grade_path_when_none_exist(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run_dir = Path(scratch)
            self.assertEqual(packaging_source_dir(run_dir), run_dir / "png")

    def test_dither_prefers_stars_then_grade(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run_dir = Path(scratch)
            (run_dir / "png").mkdir()
            self.assertEqual(dither_source_dir(run_dir), run_dir / "png")
            (run_dir / "png-stars").mkdir()
            self.assertEqual(dither_source_dir(run_dir), run_dir / "png-stars")

    def test_dither_override_wins(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            run_dir = Path(scratch) / "run"
            override = Path(scratch) / "custom"
            self.assertEqual(dither_source_dir(run_dir, str(override)), override)


if __name__ == "__main__":
    unittest.main()
