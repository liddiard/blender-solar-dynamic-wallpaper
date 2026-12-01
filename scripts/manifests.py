"""Typed views of the JSON handoffs between pipeline stages.

The stages communicate through `manifest.json`, `grade.json`, `stars.json` and
`dither.json`. These `TypedDict` declarations document the fields each stage
writes and reads, and the source-selection helpers make the fallback order
explicit instead of repeating it in every consumer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, TypedDict

from pipeline import repo_path


class FrameStats(TypedDict):
    """Per-master statistics recorded by `render_sky.py`."""

    width: int
    height: int
    colorspace: str
    non_finite: int
    mean: float
    min: float
    p1: float
    p50: float
    p99: float
    max: float
    negative_fraction: float
    above_one_fraction: float
    row_step_max: float


class ManifestFrame(TypedDict):
    """One rendered frame in `manifest.json`."""

    elevation_deg: float
    sun_azimuth_deg: float
    sky_overrides: dict[str, Any]
    master: str
    master_bytes: int
    anchor_preview: str | None
    fixed_preview: str | None
    exposure_ev: float
    preview_ev_fixed: float
    suggested_ev_for_midgrey: float | None
    render_seconds: float
    stats: FrameStats


class RunManifest(TypedDict):
    """The render stage's `manifest.json`."""

    schema: int
    run: dict[str, Any]
    blender: dict[str, Any]
    camera: dict[str, float]
    checks: dict[str, Any]
    config: dict[str, Any]
    sheets: dict[str, str]
    frames: list[ManifestFrame]
    totals: dict[str, Any]


class GradeFrame(TypedDict):
    """One graded frame in `grade.json`."""

    elevation_deg: float
    sun_azimuth_deg: float
    ev: float
    file: str
    bytes: int
    width: int
    height: int
    bit_depth: int
    color_type: int
    has_iccp: bool
    has_cicp: bool
    colorspace: str
    mean: float
    max: float
    white_clip_fraction: float
    black_clip_fraction: float


class GradeOutput(TypedDict):
    """Output format facts recorded by `grade_sky.py`."""

    format: str
    bit_depth: int
    color_mode: str
    width: int
    height: int


class GradeManifest(TypedDict):
    """The grade stage's `grade.json`."""

    schema: int
    run: dict[str, Any]
    camera: dict[str, float]
    display: dict[str, Any]
    output: GradeOutput
    frames: list[GradeFrame]


class StarsFrame(TypedDict):
    """One composited frame in `stars.json`."""

    elevation_deg: float
    fade: float
    source: str
    file: str
    stars_visible: int
    max_added_code: float
    clipped_values: int
    bytes: int


class StarsManifest(TypedDict):
    """The star-compositing stage's `stars.json`."""

    schema: int
    run: dict[str, Any]
    settings: dict[str, Any]
    output: dict[str, Any]
    catalog: dict[str, Any]
    frames: list[StarsFrame]


class DitherFrame(TypedDict):
    """One dithered frame in `dither.json`."""

    elevation_deg: float
    file: str
    rms_lsb8: float
    clipped_pixels: int
    bytes: int


class DitherManifest(TypedDict):
    """The dither stage's `dither.json`."""

    run: dict[str, Any]
    source_dir: str
    output_dir: str
    amplitude_lsb8: float
    amplitude_16bit: float
    seed: int
    noise: str
    grain: int
    frames: list[DitherFrame]


def packaging_source_dir(run_dir: Path, override: str | None = None) -> Path:
    """Choose the PNG directory `build_wallpaper.py` should package.

    Prefers the most processed set that exists: dithered, then starred, then
    the raw grade. An explicit override wins over the fallback chain.
    """
    if override:
        return repo_path(override)
    candidates = (
        run_dir / "png-dithered",
        run_dir / "png-stars",
        run_dir / "png",
    )
    return next(
        (candidate for candidate in candidates if candidate.is_dir()),
        run_dir / "png",
    )


def dither_source_dir(run_dir: Path, override: str | None = None) -> Path:
    """Choose the PNG directory `dither_pngs.py` should read.

    Uses the star-composited set when it exists, otherwise the raw grade.
    """
    if override:
        return repo_path(override)
    stars_dir = run_dir / "png-stars"
    return stars_dir if stars_dir.is_dir() else run_dir / "png"
