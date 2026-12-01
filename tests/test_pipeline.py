"""Tests for the shared CLI, path and JSON helpers."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pipeline import (
    parse_elevations,
    relative_path,
    select_frames,
    write_json_atomic,
)


class ParseElevationsTest(unittest.TestCase):
    def test_parses_signed_values(self) -> None:
        self.assertEqual(parse_elevations("+20,0,-18"), [20.0, 0.0, -18.0])

    def test_ignores_empty_parts(self) -> None:
        self.assertEqual(parse_elevations(" 1, , -2, "), [1.0, -2.0])


class SelectFramesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.frames = [
            {"elevation_deg": 20.0, "name": "high"},
            {"elevation_deg": -24.0, "name": "low"},
            {"elevation_deg": 0.0, "name": "horizon"},
        ]

    def test_none_selects_every_frame_sorted(self) -> None:
        selected = select_frames(self.frames, None)
        self.assertEqual(
            [frame["elevation_deg"] for frame in selected], [-24.0, 0.0, 20.0]
        )

    def test_empty_selects_every_frame(self) -> None:
        self.assertEqual(len(select_frames(self.frames, "")), 3)

    def test_subset_is_sorted_by_elevation(self) -> None:
        selected = select_frames(self.frames, "20,-24")
        self.assertEqual([frame["elevation_deg"] for frame in selected], [-24.0, 20.0])

    def test_missing_elevation_raises(self) -> None:
        with self.assertRaisesRegex(ValueError, r"no frame at elevation"):
            select_frames(self.frames, "20,5")


class RelativePathTest(unittest.TestCase):
    def test_inside_base_is_relative(self) -> None:
        self.assertEqual(
            relative_path(Path("/run/png/a.png"), Path("/run")), "png/a.png"
        )

    def test_outside_base_is_absolute_string(self) -> None:
        self.assertEqual(
            relative_path(Path("/other/a.png"), Path("/run")), "/other/a.png"
        )


class JsonHelpersTest(unittest.TestCase):
    def test_atomic_write_leaves_no_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "data.json"
            write_json_atomic(path, {"value": 1})
            self.assertEqual(json.loads(path.read_text()), {"value": 1})
            self.assertEqual(list(path.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
