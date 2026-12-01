"""Tests for the deterministic star-field model."""

from __future__ import annotations

import unittest

import numpy as np

import stars


class ResolveSettingsTest(unittest.TestCase):
    def test_defaults_apply_when_block_is_absent(self) -> None:
        settings = stars.resolve_settings({})
        self.assertEqual(settings["count"], stars.DEFAULT_SETTINGS["count"])
        self.assertEqual(settings["fade"], stars.DEFAULT_SETTINGS["fade"])

    def test_nested_blocks_merge_partially(self) -> None:
        settings = stars.resolve_settings(
            {"stars": {"count": 10, "fade": {"start_elevation_deg": -2}}}
        )
        self.assertEqual(settings["count"], 10)
        self.assertEqual(settings["fade"]["start_elevation_deg"], -2.0)
        self.assertEqual(
            settings["fade"]["full_elevation_deg"],
            stars.DEFAULT_SETTINGS["fade"]["full_elevation_deg"],
        )


class ValidateSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = stars.resolve_settings({})

    def assert_invalid(self, path: list[str], value: object) -> None:
        settings = stars.resolve_settings({})
        target = settings
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        with self.assertRaises(ValueError):
            stars.validate_settings(settings)

    def test_defaults_are_valid(self) -> None:
        stars.validate_settings(self.settings)

    def test_count_must_be_positive(self) -> None:
        self.assert_invalid(["count"], 0)

    def test_seed_must_be_non_negative(self) -> None:
        self.assert_invalid(["seed"], -1)

    def test_fade_start_must_be_warmer_than_full(self) -> None:
        self.assert_invalid(["fade", "start_elevation_deg"], -18.0)

    def test_temperature_order_is_enforced(self) -> None:
        self.assert_invalid(["temperature", "median_k"], 2500.0)

    def test_temperature_range_is_enforced(self) -> None:
        self.assert_invalid(["temperature", "min_k"], 1000.0)

    def test_log_sigma_must_be_positive(self) -> None:
        self.assert_invalid(["temperature", "log_sigma"], 0.0)

    def test_brightness_min_must_be_below_one(self) -> None:
        self.assert_invalid(["brightness", "min"], 1.0)

    def test_brightness_power_must_be_positive(self) -> None:
        self.assert_invalid(["brightness", "power"], 0.0)

    def test_halo_peak_must_be_in_range(self) -> None:
        self.assert_invalid(["halo", "peak"], 1.1)

    def test_halo_sigma_must_be_positive(self) -> None:
        self.assert_invalid(["halo", "sigma_px"], 0.0)

    def test_halo_radius_must_be_non_negative(self) -> None:
        self.assert_invalid(["halo", "radius_px"], -1)


class ColourModelTest(unittest.TestCase):
    def test_blackbody_colours_are_warm_to_blue(self) -> None:
        warm = stars.blackbody_linear_p3(np.array([3000.0]))[0]
        neutral = stars.blackbody_linear_p3(np.array([6500.0]))[0]
        blue = stars.blackbody_linear_p3(np.array([10000.0]))[0]
        self.assertTrue(np.all(np.isfinite(np.concatenate([warm, neutral, blue]))))
        self.assertGreater(warm[0], warm[2])
        self.assertGreater(blue[2], blue[0])
        self.assertLess(float(neutral.max() - neutral.min()), 0.15)

    def test_srgb_encoding_endpoints_and_midpoint(self) -> None:
        encoded = stars.encode_srgb(np.array([0.0, 0.5, 1.0]))
        self.assertEqual(encoded[0], 0.0)
        self.assertAlmostEqual(encoded[2], 1.0)
        self.assertGreater(encoded[1], 0.5)


class CatalogTest(unittest.TestCase):
    def settings(self, seed: int = 7) -> dict:
        return stars.resolve_settings({"stars": {"count": 50, "seed": seed}})

    def test_catalog_is_deterministic(self) -> None:
        first = stars.sample_catalog(100, 50, self.settings())
        second = stars.sample_catalog(100, 50, self.settings())
        np.testing.assert_array_equal(first.x, second.x)
        np.testing.assert_array_equal(first.y, second.y)
        np.testing.assert_array_equal(first.display_color, second.display_color)

    def test_catalog_respects_bounds_and_count(self) -> None:
        catalog = stars.sample_catalog(100, 50, self.settings())
        self.assertEqual(catalog.x.size, 50)
        self.assertTrue(np.all(catalog.x >= 0))
        self.assertTrue(np.all(catalog.x < 100))
        self.assertTrue(np.all(catalog.y >= 0))
        self.assertTrue(np.all(catalog.y < 50))
        self.assertEqual(catalog.display_color.shape, (50, 3))
        self.assertEqual(catalog.display_color.dtype, np.float32)

    def test_different_seeds_change_the_catalog(self) -> None:
        first = stars.sample_catalog(100, 50, self.settings(seed=7))
        second = stars.sample_catalog(100, 50, self.settings(seed=8))
        self.assertFalse(np.array_equal(first.x, second.x))

    def test_digest_is_stable_and_sensitive(self) -> None:
        catalog = stars.sample_catalog(100, 50, self.settings())
        self.assertEqual(stars.catalog_digest(catalog), stars.catalog_digest(catalog))
        changed = stars.StarCatalog(
            x=catalog.x,
            y=catalog.y,
            temperature_k=catalog.temperature_k,
            brightness=catalog.brightness + 0.1,
            display_color=catalog.display_color,
        )
        self.assertNotEqual(
            stars.catalog_digest(catalog), stars.catalog_digest(changed)
        )

    def test_summary_lists_brightest_first(self) -> None:
        catalog = stars.sample_catalog(100, 50, self.settings())
        summary = stars.catalog_summary(catalog, brightest=3)
        self.assertEqual(len(summary["brightest"]), 3)
        values = [entry["brightness"] for entry in summary["brightest"]]
        self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual(
            set(summary["temperature_k"]), {"p1", "p10", "p50", "p90", "p99"}
        )


class FadeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = stars.resolve_settings({})

    def test_endpoints_and_midpoint(self) -> None:
        self.assertEqual(stars.fade_factor(-4.0, self.settings), 0.0)
        self.assertEqual(stars.fade_factor(-18.0, self.settings), 1.0)
        self.assertAlmostEqual(stars.fade_factor(-11.0, self.settings), 0.5)
        self.assertEqual(stars.fade_factor(-3.0, self.settings), 0.0)
        self.assertEqual(stars.fade_factor(-19.0, self.settings), 1.0)


class StarLayerTest(unittest.TestCase):
    def test_core_pixel_is_written(self) -> None:
        catalog = stars.StarCatalog(
            x=np.array([2]),
            y=np.array([3]),
            temperature_k=np.array([6000.0]),
            brightness=np.array([1.0]),
            display_color=np.array([[1.0, 0.0, 0.0]], dtype=np.float32),
        )
        settings = stars.resolve_settings(
            {"stars": {"halo": {"peak": 0.0, "radius_px": 0, "sigma_px": 1.0}}}
        )
        layer = stars.build_star_layer(catalog, 5, 5, settings)
        self.assertEqual(layer.shape, (5, 5, 3))
        np.testing.assert_array_equal(layer[3, 2], [1.0, 0.0, 0.0])
        self.assertAlmostEqual(float(layer.sum()), 1.0)

    def test_halo_is_clipped_at_frame_edges(self) -> None:
        catalog = stars.StarCatalog(
            x=np.array([0]),
            y=np.array([0]),
            temperature_k=np.array([6000.0]),
            brightness=np.array([1.0]),
            display_color=np.array([[1.0, 1.0, 1.0]], dtype=np.float32),
        )
        settings = stars.resolve_settings(
            {"stars": {"halo": {"peak": 0.5, "radius_px": 1, "sigma_px": 1.0}}}
        )
        layer = stars.build_star_layer(catalog, 4, 4, settings)
        self.assertEqual(layer.shape, (4, 4, 3))
        self.assertGreater(float(layer.sum()), 1.0)


if __name__ == "__main__":
    unittest.main()
