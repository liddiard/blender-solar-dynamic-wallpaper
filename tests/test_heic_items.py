"""Tests for the shared ImageIO HEIC decoder wrapper."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from heic_items import decode_heic_items


class DecodeHeicItemsTest(unittest.TestCase):
    def test_returns_sorted_decoded_paths(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            directory = Path(scratch)
            (directory / "item-2.png").write_bytes(b"")
            (directory / "item-1.png").write_bytes(b"")
            result = mock.Mock(returncode=0, stdout="2", stderr="")
            with mock.patch("heic_items.subprocess.run", return_value=result):
                decoded = decode_heic_items(Path("wallpaper.heic"), directory)
        self.assertEqual([path.name for path in decoded], ["item-1.png", "item-2.png"])

    def test_decoder_failure_is_a_cli_error(self) -> None:
        result = mock.Mock(returncode=1, stdout="bad output", stderr="bad error")
        with (
            mock.patch("heic_items.subprocess.run", return_value=result),
            self.assertRaisesRegex(SystemExit, "ImageIO decode failed"),
        ):
            decode_heic_items(Path("wallpaper.heic"), Path("unused"))


if __name__ == "__main__":
    unittest.main()
