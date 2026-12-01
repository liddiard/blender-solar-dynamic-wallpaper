"""Tests for the display-space dither generator."""

from __future__ import annotations

import unittest

import numpy as np

from dither_pngs import tpdf_noise


class TpdfNoiseTest(unittest.TestCase):
    def test_shape_and_amplitude(self) -> None:
        noise = tpdf_noise(10, 12, 4.0, np.random.default_rng(0))
        self.assertEqual(noise.shape, (10, 12))
        self.assertLessEqual(float(np.abs(noise).max()), 4.0)

    def test_same_seed_is_reproducible(self) -> None:
        first = tpdf_noise(10, 12, 4.0, np.random.default_rng(1))
        second = tpdf_noise(10, 12, 4.0, np.random.default_rng(1))
        np.testing.assert_array_equal(first, second)

    def test_different_seeds_differ(self) -> None:
        first = tpdf_noise(10, 12, 4.0, np.random.default_rng(1))
        second = tpdf_noise(10, 12, 4.0, np.random.default_rng(2))
        self.assertFalse(np.array_equal(first, second))

    def test_grain_repeats_cells_and_crops_to_size(self) -> None:
        noise = tpdf_noise(5, 7, 4.0, np.random.default_rng(3), grain=2)
        self.assertEqual(noise.shape, (5, 7))
        self.assertEqual(noise[0, 0], noise[1, 1])
        self.assertEqual(noise[2, 2], noise[3, 2])
        self.assertEqual(noise[4, 4], noise[4, 5])

    def test_zero_grain_is_treated_as_one(self) -> None:
        noise = tpdf_noise(4, 4, 4.0, np.random.default_rng(4), grain=0)
        self.assertEqual(noise.shape, (4, 4))


if __name__ == "__main__":
    unittest.main()
