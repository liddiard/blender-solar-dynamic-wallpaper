"""Tests for wallpapper metadata parsing and manifest generation."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import wallpapper
from build_wallpaper import hevc_quality, solar_azimuths, write_wallpapper_manifest
from wallpapper import parse_metadata

SAMPLE_METADATA = """
[SOLAR]
image index: 0, azimuth: 0.0, altitude: -24.0
image index: 0, azimuth: 45.0, altitude: -24.0
image index: 1, azimuth: 0.0, altitude: 0.0
[APPEARANCE]
image index: 2, dark
image index: 3, light
"""


class ParseMetadataTest(unittest.TestCase):
    def test_parses_solar_and_appearance_blocks(self) -> None:
        metadata = parse_metadata(SAMPLE_METADATA)
        self.assertEqual(len(metadata["solar"]), 3)
        self.assertEqual(metadata["solar"][0]["index"], 0)
        self.assertEqual(metadata["solar"][0]["altitude"], -24.0)
        self.assertEqual(metadata["appearance"], {"dark": 2, "light": 3})

    def test_ignores_solar_looking_lines_outside_the_block(self) -> None:
        metadata = parse_metadata("image index: 0, azimuth: 0, altitude: 0")
        self.assertEqual(metadata["solar"], [])


class SolarAzimuthsTest(unittest.TestCase):
    def test_default_ring(self) -> None:
        self.assertEqual(
            solar_azimuths(),
            [0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0],
        )

    def test_custom_step(self) -> None:
        self.assertEqual(solar_azimuths(90), [0.0, 90.0, 180.0, 270.0])

    def test_step_must_divide_360(self) -> None:
        for step in (0, 50, 181):
            with self.assertRaises(ValueError):
                solar_azimuths(step)


class WallpapperManifestTest(unittest.TestCase):
    def test_orders_frames_brightest_first_and_marks_one_primary(self) -> None:
        frames = [
            {"elevation_deg": 0, "file": "png/sky_e+00.000.png"},
            {"elevation_deg": 20, "file": "png/sky_e+20.000.png"},
        ]
        with tempfile.TemporaryDirectory() as scratch:
            png_dir = Path(scratch)
            manifest_path = write_wallpapper_manifest(png_dir, frames)
            entries = json.loads(manifest_path.read_text())
        self.assertEqual(len(entries), 2 * len(solar_azimuths()))
        self.assertEqual(entries[0]["altitude"], 20.0)
        self.assertEqual(entries[-1]["altitude"], 0.0)
        self.assertEqual(entries[0]["fileName"], "sky_e+20.000.png")
        self.assertEqual(sum(entry["isPrimary"] for entry in entries), 1)
        self.assertTrue(entries[0]["isPrimary"])
        self.assertEqual([entry["azimuth"] for entry in entries[:8]], solar_azimuths())


class EncodeCommandTest(unittest.TestCase):
    def encode_command(self, quality: float) -> list[str]:
        completed = subprocess.CompletedProcess([], 0, stdout="ok", stderr="")
        with mock.patch("wallpapper.subprocess.run", return_value=completed) as run:
            self.assertEqual(
                wallpapper.encode(Path("wallpapper.json"), Path("out.heic"), quality),
                "ok",
            )
        return run.call_args.args[0]

    def test_default_quality_keeps_the_original_command(self) -> None:
        self.assertEqual(
            self.encode_command(1.0),
            ["wallpapper", "-i", "wallpapper.json", "-o", "out.heic"],
        )

    def test_non_default_quality_is_forwarded(self) -> None:
        self.assertEqual(self.encode_command(0.99)[-2:], ["-q", "0.99"])


class QualityParseTest(unittest.TestCase):
    def test_accepts_values_in_range(self) -> None:
        self.assertEqual(hevc_quality("0.99"), 0.99)
        self.assertEqual(hevc_quality("1"), 1.0)

    def test_rejects_values_outside_range(self) -> None:
        for value in ("0", "-0.1", "1.1"):
            with self.assertRaises(argparse.ArgumentTypeError):
                hevc_quality(value)

    def test_rejects_non_numeric(self) -> None:
        with self.assertRaises(argparse.ArgumentTypeError):
            hevc_quality("fast")


if __name__ == "__main__":
    unittest.main()
