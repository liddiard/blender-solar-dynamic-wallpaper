"""Tests for pure config validation, frame planning and camera math."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

import sky_plan
from tests.support import minimal_config


class WallpaperSizeTest(unittest.TestCase):
    def test_uses_wallpaper_block(self) -> None:
        self.assertEqual(sky_plan.wallpaper_size(minimal_config()), (64, 64))

    def test_falls_back_to_square_render_resolution(self) -> None:
        config = minimal_config()
        del config["wallpaper"]
        config["render"]["resolution"] = 128
        self.assertEqual(sky_plan.wallpaper_size(config), (128, 128))


class CameraPlanTest(unittest.TestCase):
    def test_derives_pitch_extents_and_lens(self) -> None:
        plan = sky_plan.plan_camera(minimal_config())
        self.assertAlmostEqual(plan.pitch_deg, 14.5)
        self.assertAlmostEqual(plan.frame_bottom_deg, 0.5)
        self.assertAlmostEqual(plan.frame_top_deg, 28.5)
        expected_lens = (36.0 / 2.0) / math.tan(math.radians(14.0))
        self.assertAlmostEqual(plan.lens_mm, expected_lens)

    def test_rotation_matches_heading_and_pitch(self) -> None:
        config = minimal_config()
        config["camera"]["heading_deg"] = 10.0
        plan = sky_plan.plan_camera(config)
        rotation = plan.rotation_euler
        self.assertAlmostEqual(rotation[0], math.radians(104.5))
        self.assertEqual(rotation[1], 0.0)
        self.assertAlmostEqual(rotation[2], math.radians(-10.0))


class ExposureTest(unittest.TestCase):
    def test_clamps_below_and_above_schedule(self) -> None:
        plans = sky_plan.frame_plans(minimal_config())
        self.assertEqual(sky_plan.exposure_at(-90.0, plans), 5.2)
        self.assertEqual(sky_plan.exposure_at(90.0, plans), -4.92)

    def test_interpolates_in_stops(self) -> None:
        plans = sky_plan.frame_plans(minimal_config())
        self.assertAlmostEqual(sky_plan.exposure_at(10.0, plans), -4.18)

    def test_empty_schedule_raises(self) -> None:
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            sky_plan.exposure_at(0.0, [])


class FramePlanTest(unittest.TestCase):
    def test_merges_sky_overrides_and_azimuth(self) -> None:
        config = minimal_config()
        config["sun_positions"].append(
            {
                "elevation_deg": 30,
                "exposure_ev": -4.0,
                "azimuth_deg": 180,
                "sky": {"aerosol_density": 0.2},
            }
        )
        plans = sky_plan.frame_plans(config)
        frame = plans[-1]
        self.assertEqual(frame.sun_azimuth_deg, 180.0)
        self.assertEqual(frame.sky_overrides, {"aerosol_density": 0.2})
        self.assertEqual(frame.sky["aerosol_density"], 0.2)
        self.assertEqual(frame.sky["air_density"], 1.8)
        self.assertEqual(frame.sky["sun_azimuth_deg"], 180.0)
        self.assertEqual(config["sky"]["aerosol_density"], 0.8)

    def test_ad_hoc_frame_uses_base_sky_and_interpolated_exposure(self) -> None:
        frame = sky_plan.frame_plan_for(minimal_config(), 10.0)
        self.assertEqual(frame.sun_azimuth_deg, 0.0)
        self.assertEqual(frame.sky_overrides, {})
        self.assertEqual(frame.sky["air_density"], 1.8)
        self.assertAlmostEqual(frame.exposure_ev, -4.18)

    def test_configured_frame_keeps_its_overrides(self) -> None:
        config = minimal_config()
        config["sun_positions"][0]["sky"] = {"aerosol_density": 0.4}
        frame = sky_plan.frame_plan_for(config, -24.0)
        self.assertEqual(frame.sky_overrides, {"aerosol_density": 0.4})
        self.assertEqual(frame.sky["aerosol_density"], 0.4)

    def test_unknown_override_key_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"][0]["sky"] = {"bogus": 1}
        with self.assertRaisesRegex(ValueError, "unknown keys"):
            sky_plan.frame_plans(config)

    def test_azimuth_inside_sky_override_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"][0]["sky"] = {"sun_azimuth_deg": 10}
        with self.assertRaisesRegex(ValueError, "azimuth_deg instead"):
            sky_plan.frame_plans(config)

    def test_non_numeric_override_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"][0]["sky"] = {"aerosol_density": "high"}
        with self.assertRaisesRegex(TypeError, "must be a number"):
            sky_plan.frame_plans(config)

    def test_non_finite_override_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"][0]["sky"] = {"aerosol_density": float("nan")}
        with self.assertRaisesRegex(ValueError, "not finite"):
            sky_plan.frame_plans(config)

    def test_sun_disc_override_must_be_boolean(self) -> None:
        config = minimal_config()
        config["sun_positions"][0]["sky"] = {"sun_disc": 1}
        with self.assertRaisesRegex(TypeError, "must be a boolean"):
            sky_plan.frame_plans(config)


class FrameNameTest(unittest.TestCase):
    def test_explicit_sign_and_three_decimals(self) -> None:
        self.assertEqual(sky_plan.frame_name(-24), "sky_e-24.000")
        self.assertEqual(sky_plan.frame_name(0), "sky_e+00.000")
        self.assertEqual(sky_plan.frame_name(7.5), "sky_e+07.500")


class DirectionVectorTest(unittest.TestCase):
    def assert_direction(
        self,
        azimuth_deg: float,
        elevation_deg: float,
        expected: tuple[float, float, float],
    ) -> None:
        actual = sky_plan.direction_vector(azimuth_deg, elevation_deg)
        for value, wanted in zip(actual, expected):
            self.assertAlmostEqual(value, wanted)

    def test_cardinal_directions(self) -> None:
        self.assert_direction(0, 0, (0.0, 1.0, 0.0))
        self.assert_direction(90, 0, (1.0, 0.0, 0.0))
        self.assert_direction(0, 90, (0.0, 0.0, 1.0))


class ValidateConfigTest(unittest.TestCase):
    def test_minimal_config_is_valid(self) -> None:
        sky_plan.validate_config(minimal_config())

    def test_missing_required_key_is_rejected(self) -> None:
        config = minimal_config()
        del config["preview"]
        with self.assertRaisesRegex(ValueError, "missing keys"):
            sky_plan.validate_config(config)

    def test_frame_bottom_below_ground_guard_is_rejected(self) -> None:
        config = minimal_config()
        config["camera"]["frame_bottom_elevation_deg"] = 0.4
        with self.assertRaisesRegex(ValueError, "must be at least"):
            sky_plan.validate_config(config)

    def test_vfov_out_of_range_is_rejected(self) -> None:
        for value in (0.0, 170.0):
            config = minimal_config()
            config["camera"]["vfov_deg"] = value
            with self.assertRaisesRegex(ValueError, "between 0 and 170"):
                sky_plan.validate_config(config)

    def test_sensor_out_of_range_is_rejected(self) -> None:
        for value in (0.0, 101.0):
            config = minimal_config()
            config["camera"]["sensor_mm"] = value
            with self.assertRaisesRegex(ValueError, "between 0 and 100"):
                sky_plan.validate_config(config)

    def test_small_wallpaper_is_rejected(self) -> None:
        config = minimal_config()
        config["wallpaper"] = {"width": 15, "height": 64}
        with self.assertRaisesRegex(ValueError, "at least 16x16"):
            sky_plan.validate_config(config)

    def test_empty_schedule_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"] = []
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            sky_plan.validate_config(config)

    def test_unsorted_schedule_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"] = [
            {"elevation_deg": 0, "exposure_ev": 0},
            {"elevation_deg": -24, "exposure_ev": 1},
        ]
        with self.assertRaisesRegex(ValueError, "sorted by ascending"):
            sky_plan.validate_config(config)

    def test_duplicate_elevation_is_rejected(self) -> None:
        config = minimal_config()
        config["sun_positions"] = [
            {"elevation_deg": -24, "exposure_ev": 0},
            {"elevation_deg": -24, "exposure_ev": 1},
        ]
        with self.assertRaisesRegex(ValueError, "duplicate elevations"):
            sky_plan.validate_config(config)

    def test_invalid_star_settings_are_rejected(self) -> None:
        config = minimal_config()
        config["stars"] = {"count": 0}
        with self.assertRaisesRegex(ValueError, "stars.count"):
            sky_plan.validate_config(config)


class LoadConfigTest(unittest.TestCase):
    def test_reads_and_validates_json(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "sky.json"
            path.write_text('{"run": {}}')
            with self.assertRaisesRegex(ValueError, "missing keys"):
                sky_plan.load_config(path)

    def test_valid_file_is_returned(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "sky.json"
            path.write_text(json.dumps(minimal_config()))
            self.assertEqual(sky_plan.load_config(path)["run"]["tag"], "test")


if __name__ == "__main__":
    unittest.main()
