"""Tests for the banding statistics."""

from __future__ import annotations

import unittest

from check_banding import profile_stats


class ProfileStatsTest(unittest.TestCase):
    def test_constant_column_has_one_plateau(self) -> None:
        stats = profile_stats([5, 5, 5, 5])
        self.assertEqual(stats["plateau"], 4)
        self.assertEqual(stats["changing"], 0.0)
        self.assertEqual(stats["levels"], 1)

    def test_alternating_column_changes_every_row(self) -> None:
        stats = profile_stats([0, 1, 0, 1])
        self.assertEqual(stats["plateau"], 1)
        self.assertEqual(stats["changing"], 1.0)
        self.assertEqual(stats["levels"], 2)

    def test_single_value_column_is_handled(self) -> None:
        stats = profile_stats([7])
        self.assertEqual(stats["plateau"], 1)
        self.assertEqual(stats["changing"], 0.0)
        self.assertEqual(stats["levels"], 1)


if __name__ == "__main__":
    unittest.main()
