"""Read and write 16-bit Display P3 PNGs for the post-processing stages.

The graded frames are 16-bit RGB PNGs tagged with the Display P3 profile. Both
the star compositor and the dither stage need to read and write that exact
format, so the ImageMagick calls live here rather than in either script.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

DISPLAY_P3_PROFILE = "/System/Library/ColorSync/Profiles/Display P3.icc"
CODE_16BIT_MAX = 65535
# One 8-bit code step expressed in 16-bit units.
CODE_STEP_8BIT = CODE_16BIT_MAX / 255.0


def read_rgb16(path: Path, width: int, height: int) -> np.ndarray:
    """Read a PNG as a `(height, width, 3)` array of 16-bit codes."""
    result = subprocess.run(
        ["magick", str(path), "-depth", "16", "-endian", "MSB", "rgb:-"],
        capture_output=True,
        check=True,
    )
    expected = width * height * 3 * 2
    if len(result.stdout) != expected:
        raise RuntimeError(
            f"{path} yielded {len(result.stdout)} bytes, expected {expected}"
        )
    return (
        np.frombuffer(result.stdout, dtype=">u2")
        .astype(np.int32)
        .reshape(height, width, 3)
    )


def write_rgb16(path: Path, pixels: np.ndarray) -> None:
    """Write a `(height, width, 3)` code array as a 16-bit Display P3 PNG."""
    height, width = pixels.shape[:2]
    payload = np.clip(pixels, 0, CODE_16BIT_MAX).astype(">u2").tobytes()
    subprocess.run(
        [
            "magick",
            "-size",
            f"{width}x{height}",
            "-depth",
            "16",
            "-endian",
            "MSB",
            "rgb:-",
            "-profile",
            DISPLAY_P3_PROFILE,
            # Keep output byte-reproducible: without this, ImageMagick embeds
            # creation/modification timestamps in tEXt chunks.
            "-define",
            "png:exclude-chunks=date,time",
            str(path),
        ],
        input=payload,
        check=True,
    )
