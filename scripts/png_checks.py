"""Shared PNG handoff checks for the post-processing stages.

The grade, star and dither stages all require the same 16-bit Display P3 RGB
handoff. Each stage enables only the checks it needs, so the shared mechanics
do not add validation a stage did not already perform.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from png_util import png_header

PNG_BIT_DEPTH = 16
PNG_COLOR_TYPE_RGB = 2


def check_png_header(
    header: Mapping[str, Any],
    *,
    label: str,
    width: int | None = None,
    height: int | None = None,
    bit_depth: int | None = None,
    color_type: int | None = None,
    require_iccp: bool = False,
) -> None:
    """Raise `RuntimeError` when a parsed PNG header fails the requested checks.

    A `None` check is skipped. This lets each stage retain its existing checks:
    the grade verifies depth, colour type and profile; the star compositor also
    verifies dimensions; the dither stage only verifies depth and profile.
    """
    if width is not None and (header["width"] != width or header["height"] != height):
        raise RuntimeError(
            f"{label} is {header['width']}x{header['height']}, "
            f"expected {width}x{height}"
        )
    if bit_depth is not None and header["bit_depth"] != bit_depth:
        raise RuntimeError(
            f"{label} stores {header['bit_depth']} bits per sample, "
            f"expected {bit_depth}"
        )
    if color_type is not None and header["color_type"] != color_type:
        raise RuntimeError(
            f"{label} has PNG colour type {header['color_type']}, expected {color_type}"
        )
    if require_iccp and not header["has_iccp"]:
        raise RuntimeError(f"{label} carries no ICC profile")


def require_png(
    path: Path,
    *,
    width: int | None = None,
    height: int | None = None,
    bit_depth: int | None = None,
    color_type: int | None = None,
    require_iccp: bool = False,
) -> dict[str, Any]:
    """Read a PNG header and run the requested handoff checks."""
    header = png_header(path)
    check_png_header(
        header,
        label=str(path),
        width=width,
        height=height,
        bit_depth=bit_depth,
        color_type=color_type,
        require_iccp=require_iccp,
    )
    return header
