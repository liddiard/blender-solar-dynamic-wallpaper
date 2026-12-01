"""Decode HEIC image items with macOS ImageIO.

`heif-convert` (libheif) ignores the embedded ICC profile, so verification uses
the same ImageIO decoder macOS uses. Both the packaging check and the banding
check need this wrapper, so it lives here rather than in either stage.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from pipeline import SCRIPTS_DIR

DECODER = SCRIPTS_DIR / "decode_heic_items.swift"


def decoder_available() -> bool:
    """Whether the Swift decoder script and toolchain are present."""
    return DECODER.exists() and shutil.which("swift") is not None


def decode_heic_items(heic: Path, directory: Path) -> list[Path]:
    """Decode every image item to `directory` and return the written PNGs.

    Raises `SystemExit` with the decoder's output when ImageIO fails.
    """
    result = subprocess.run(
        ["swift", str(DECODER), str(heic), str(directory)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"ImageIO decode failed:\n{result.stdout}{result.stderr}")
    return sorted(directory.glob("item-*.png"))
