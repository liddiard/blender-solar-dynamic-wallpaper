"""Render scene-linear sky masters and review previews from a JSON config.

Run from the repository root:

    blender -b --factory-startup --python-exit-code 1 -P scripts/render_sky.py -- \
        --config config/sky.json

    # look-dev sweep: previews only, no masters
    blender -b --factory-startup --python-exit-code 1 -P scripts/render_sky.py -- \
        --sweep sky.aerosol_density=0.5,1.0,2.0 --sweep-elevation -2 \
        --tag sweep-aerosol-01

    # sign off a reviewed run
    blender -b --factory-startup --python-exit-code 1 -P scripts/render_sky.py -- \
        --approve --tag contact-01
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

# Blender runs `-P` files without adding their directory to sys.path, so the
# sibling modules below are not importable until it is.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import sky_plan
import sky_scene
from color import LUMA_WEIGHTS
from pipeline import (
    SCRIPTS_DIR,
    parse_elevations,
    repo_path,
    script_argv,
    write_json_atomic,
)

SCHEMA_VERSION = 3

# A ground hemisphere entering frame produces a near-total luminance drop
# between adjacent rows (~1.0). Sky gradients stay far below this.
HORIZON_EDGE_LIMIT = 0.35

AZIMUTH_TEST_ELEVATION_DEG = 20.0
AZIMUTH_TEST_SIZE = 256
AZIMUTH_TEST_VFOV_DEG = 90.0
AZIMUTH_TEST_SUN_SIZE_DEG = 2.0
AZIMUTH_TOLERANCE_DEG = 1.0
# Fraction of the disc peak used to isolate it from the sky for the centroid.
AZIMUTH_DISC_THRESHOLD = 0.5

# Only these paths may be swept: everything else would need scene surgery.
SWEEP_PATHS: frozenset[str] = frozenset(
    {
        "sky.aerosol_density",
        "sky.air_density",
        "sky.ozone_density",
        "sky.altitude_m",
        "sky.ground_albedo",
        "sky.sun_azimuth_deg",
        "camera.heading_deg",
        "camera.vfov_deg",
        "camera.frame_bottom_elevation_deg",
    }
)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse renderer flags."""
    parser = argparse.ArgumentParser(
        prog="render_sky.py",
        description="Render solar sky masters and review previews.",
    )
    parser.add_argument("--config", default="config/sky.json")
    parser.add_argument("--tag", help="run tag; defaults to run.tag in the config")
    parser.add_argument(
        "--elevations",
        help="comma-separated override of the elevation schedule, e.g. -6,0,2",
    )
    parser.add_argument("--no-previews", action="store_true")
    parser.add_argument("--skip-sheet", action="store_true")
    parser.add_argument(
        "--force",
        action="store_true",
        help="allow writing into a run directory that already has a manifest",
    )
    parser.add_argument(
        "--sweep",
        nargs="+",
        metavar="KEY=V1,V2",
        help="look-dev sweep over one or two config paths; renders previews only",
    )
    parser.add_argument(
        "--sweep-elevation",
        type=float,
        default=0.0,
        help="solar elevation used for --sweep renders (default: 0)",
    )
    parser.add_argument(
        "--approve",
        action="store_true",
        help="write APPROVED into an existing run directory",
    )
    return parser.parse_args(argv)


def parse_scalar(text: str) -> float | int | bool | str:
    """Parse a sweep value, preferring numbers over strings."""
    value = text.strip()
    if value.lower() in {"true", "false"}:
        return value.lower() == "true"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def utc_now() -> str:
    """ISO-8601 timestamp with an explicit UTC offset."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def config_digest(config: Mapping[str, Any]) -> str:
    """Short stable hash of the config, used to tie a run to its parameters."""
    payload = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(payload).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def use_exr_output(scene: bpy.types.Scene, config: Mapping[str, Any]) -> None:
    """Configure 32-bit float RGB OpenEXR output for masters."""
    settings = scene.render.image_settings
    settings.file_format = "OPEN_EXR"
    settings.color_mode = "RGB"
    settings.color_depth = str(config["render"]["color_depth"])
    settings.exr_codec = config["render"]["exr_codec"]


def use_png_output(scene: bpy.types.Scene) -> None:
    """Configure 8-bit RGB PNG output for review previews."""
    settings = scene.render.image_settings
    settings.file_format = "PNG"
    settings.color_mode = "RGB"
    settings.color_depth = "8"
    settings.compression = 15


def render_still(
    scene: bpy.types.Scene,
    path: Path,
    width: int,
    height: int,
    exposure: float,
) -> float:
    """Render one still to `path` and return its wall-clock duration in seconds."""
    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.view_settings.exposure = float(exposure)
    path.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(path)
    started = time.perf_counter()
    bpy.ops.render.render(write_still=True)
    return time.perf_counter() - started


def preview_size(config: Mapping[str, Any], width: int, height: int) -> tuple[int, int]:
    """Scale the output size down so its longest edge fits `preview.max_size`."""
    max_edge = int(config["preview"]["max_size"])
    scale = min(1.0, max_edge / float(max(width, height)))
    return max(1, round(width * scale)), max(1, round(height * scale))


def read_pixels(path: Path) -> tuple[np.ndarray, str]:
    """Load an image from disk as `(height, width, channels)` plus its color space."""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        channels = image.channels
        buffer = np.empty(width * height * channels, dtype=np.float32)
        image.pixels.foreach_get(buffer)
        return buffer.reshape(height, width, channels), image.colorspace_settings.name
    finally:
        bpy.data.images.remove(image)


def load_frame_stats(path: Path) -> dict[str, Any]:
    """Summarise a rendered master by reloading the file that was just written."""
    pixels, colorspace = read_pixels(path)
    rgb = pixels[:, :, :3]
    finite = np.isfinite(rgb)
    non_finite = int(finite.size - finite.sum())
    safe = np.where(finite, rgb, 0.0)

    luma = safe @ LUMA_WEIGHTS
    rows = luma.mean(axis=1)
    neighbours = np.maximum(rows[:-1], rows[1:])
    row_steps = np.abs(np.diff(rows)) / np.maximum(neighbours, 1e-12)
    p1, p50, p99 = (float(value) for value in np.percentile(luma, [1.0, 50.0, 99.0]))

    return {
        "width": int(pixels.shape[1]),
        "height": int(pixels.shape[0]),
        "colorspace": colorspace,
        "non_finite": non_finite,
        "mean": float(luma.mean()),
        "min": float(luma.min()),
        "p1": p1,
        "p50": p50,
        "p99": p99,
        "max": float(luma.max()),
        "negative_fraction": float((safe < 0.0).mean()),
        "above_one_fraction": float((safe > 1.0).mean()),
        "row_step_max": float(row_steps.max()) if row_steps.size else 0.0,
    }


def suggested_ev_for_midgrey(mean_luma: float, target: float = 0.18) -> float | None:
    """Stops of exposure that would place this frame's mean luminance at `target`."""
    if mean_luma <= 0.0:
        return None
    return float(math.log2(target / mean_luma))


# --------------------------------------------------------------------------- #
# Scene checks
# --------------------------------------------------------------------------- #


def framing_test(
    scene: bpy.types.Scene, camera: bpy.types.Object, plan: sky_plan.CameraPlan
) -> dict[str, Any]:
    """Project the frame edges back through the camera to verify the lens math."""
    samples = {
        "bottom": (plan.frame_bottom_deg, 0.0),
        "centre": (plan.pitch_deg, 0.5),
        "top": (plan.frame_top_deg, 1.0),
    }
    results: dict[str, Any] = {}
    for name, (elevation, expected_y) in samples.items():
        direction = sky_plan.direction_vector(plan.heading_deg, elevation)
        view = world_to_camera_view(scene, camera, Vector(direction) * 1000.0)
        results[name] = {
            "elevation_deg": elevation,
            "ndc_x": float(view.x),
            "ndc_y": float(view.y),
            "expected_ndc_y": expected_y,
            "within_tolerance": abs(float(view.y) - expected_y) <= 0.01
            and abs(float(view.x) - 0.5) <= 0.01,
        }
    return {
        "samples": results,
        "passed": all(item["within_tolerance"] for item in results.values()),
    }


def ndc_ray(ndc_x: float, ndc_y: float, vfov_deg: float, aspect: float) -> Vector:
    """Camera-space direction for a normalized device coordinate.

    Mirrors the projection `bpy_extras.object_utils.world_to_camera_view` uses,
    so two NDC points can be compared as an angle even away from the centre.
    """
    half_height = math.tan(math.radians(vfov_deg) / 2.0)
    half_width = half_height * aspect
    return Vector(
        (
            (2.0 * ndc_x - 1.0) * half_width,
            (2.0 * ndc_y - 1.0) * half_height,
            -1.0,
        )
    ).normalized()


def disc_centre(
    luma: np.ndarray, threshold: float = AZIMUTH_DISC_THRESHOLD
) -> tuple[float, float]:
    """Sub-pixel `(x, y)` centre of the brightest disc, in pixel coordinates.

    The sun disc is a flat, bright patch, so its brightest pixel is an arbitrary
    point on it; a luminance-weighted centroid locates the centre instead.
    """
    weights = np.where(luma >= threshold * float(luma.max()), luma, 0.0)
    rows, columns = np.indices(luma.shape)
    total = float(weights.sum())
    if total <= 0.0:
        # Degenerate all-black render: report the peak so the check fails loudly.
        peak_y, peak_x = np.unravel_index(int(np.argmax(luma)), luma.shape)
        return float(peak_x) + 0.5, float(peak_y) + 0.5
    return (
        float((weights * (columns + 0.5)).sum() / total),
        float((weights * (rows + 0.5)).sum() / total),
    )


def azimuth_test(
    scene: bpy.types.Scene,
    camera: bpy.types.Object,
    sky: bpy.types.ShaderNodeTexSky,
    config: Mapping[str, Any],
    camera_plan: sky_plan.CameraPlan,
    azimuth_deg: float,
    scratch: Path,
) -> dict[str, Any]:
    """Locate the sun disc and confirm the sky node puts it where expected.

    This is the disc-on test from the pipeline plan: rather than trusting the
    documented rotation convention, render it and measure. The expected screen
    position comes from projecting `direction_vector(sun_azimuth, elevation)`,
    so the check compares the sky node's azimuth against the same convention the
    camera uses -- the thing that actually determines composition.

    Call once per distinct azimuth in the frame schedule. The test camera is
    re-aimed at the sun rather than left at the composition heading. Composition
    can put the sun well outside the frame -- any offset beyond half the test
    field of view (45 degrees) -- where a perspective projection blows up and
    the disc cannot be measured. Aiming at the sun keeps the disc near the frame
    centre for any heading; the configured camera is verified separately by
    `framing_test`.
    """
    sun_azimuth = float(azimuth_deg)
    composition_offset = (sun_azimuth - camera_plan.heading_deg + 180.0) % 360.0 - 180.0

    test_plan = sky_plan.CameraPlan(
        heading_deg=sun_azimuth,
        vfov_deg=AZIMUTH_TEST_VFOV_DEG,
        pitch_deg=AZIMUTH_TEST_ELEVATION_DEG,
        frame_bottom_deg=AZIMUTH_TEST_ELEVATION_DEG - AZIMUTH_TEST_VFOV_DEG / 2.0,
        frame_top_deg=AZIMUTH_TEST_ELEVATION_DEG + AZIMUTH_TEST_VFOV_DEG / 2.0,
        lens_mm=(camera_plan.sensor_mm / 2.0)
        / math.tan(math.radians(AZIMUTH_TEST_VFOV_DEG / 2.0)),
        sensor_mm=camera_plan.sensor_mm,
    )

    original = {
        "lens": camera.data.lens,
        "rotation": tuple(camera.rotation_euler),
        "sun_disc": sky.sun_disc,
        "sun_size": sky.sun_size,
        "sun_elevation": sky.sun_elevation,
        "sun_rotation": sky.sun_rotation,
        "width": scene.render.resolution_x,
        "height": scene.render.resolution_y,
    }
    path = scratch / "azimuth-test.exr"

    try:
        sky.sun_disc = True
        sky.sun_size = math.radians(AZIMUTH_TEST_SUN_SIZE_DEG)
        sky.sun_elevation = math.radians(AZIMUTH_TEST_ELEVATION_DEG)
        sky.sun_rotation = math.radians(sun_azimuth)
        camera.data.lens = test_plan.lens_mm
        camera.rotation_euler = test_plan.rotation_euler
        # Square test frame: the projection below assumes hfov == vfov.
        scene.render.resolution_x = AZIMUTH_TEST_SIZE
        scene.render.resolution_y = AZIMUTH_TEST_SIZE
        bpy.context.view_layer.update()

        direction = sky_plan.direction_vector(sun_azimuth, AZIMUTH_TEST_ELEVATION_DEG)
        predicted = world_to_camera_view(scene, camera, Vector(direction) * 1000.0)
        use_exr_output(scene, config)
        render_still(scene, path, AZIMUTH_TEST_SIZE, AZIMUTH_TEST_SIZE, 0.0)
        pixels, _ = read_pixels(path)
        luma = pixels[:, :, :3] @ LUMA_WEIGHTS
    finally:
        camera.data.lens = original["lens"]
        camera.rotation_euler = original["rotation"]
        sky.sun_disc = original["sun_disc"]
        sky.sun_size = original["sun_size"]
        sky.sun_elevation = original["sun_elevation"]
        sky.sun_rotation = original["sun_rotation"]
        scene.render.resolution_x = original["width"]
        scene.render.resolution_y = original["height"]
        bpy.context.view_layer.update()
        path.unlink(missing_ok=True)

    height, width = luma.shape
    centre_x, centre_y = disc_centre(luma)
    measured_x = centre_x / float(width)
    measured_y = centre_y / float(height)
    pixel_error = math.hypot(
        (measured_x - float(predicted.x)) * width,
        (measured_y - float(predicted.y)) * height,
    )
    # Compare the two screen positions as an angle so the tolerance means the
    # same thing regardless of how far from the centre the disc lands.
    aspect = width / float(height)
    predicted_ray = ndc_ray(
        float(predicted.x), float(predicted.y), AZIMUTH_TEST_VFOV_DEG, aspect
    )
    measured_ray = ndc_ray(measured_x, measured_y, AZIMUTH_TEST_VFOV_DEG, aspect)
    cosine = max(-1.0, min(1.0, predicted_ray.dot(measured_ray)))
    degree_error = math.degrees(math.acos(cosine))

    return {
        "composition_offset_deg": composition_offset,
        "sun_azimuth_deg": sun_azimuth,
        "test_camera": {
            "heading_deg": test_plan.heading_deg,
            "elevation_deg": test_plan.pitch_deg,
            "vfov_deg": test_plan.vfov_deg,
            "size_px": AZIMUTH_TEST_SIZE,
        },
        "sun_size_deg": AZIMUTH_TEST_SUN_SIZE_DEG,
        "predicted_ndc": {"x": float(predicted.x), "y": float(predicted.y)},
        "measured_ndc": {"x": measured_x, "y": measured_y},
        "disc_centre_pixel": {
            "x": centre_x,
            "y": centre_y,
            "width": width,
            "height": height,
        },
        "pixel_error": pixel_error,
        "degree_error": degree_error,
        "tolerance_deg": AZIMUTH_TOLERANCE_DEG,
        "passed": degree_error <= AZIMUTH_TOLERANCE_DEG,
    }


# --------------------------------------------------------------------------- #
# Contact sheets
# --------------------------------------------------------------------------- #


def describe_look(
    config: Mapping[str, Any],
    plan: sky_plan.CameraPlan,
    frames: Sequence[sky_plan.FramePlan],
    suffix: str,
) -> str:
    """One-line description of the look, printed above a contact sheet."""
    sky = config["sky"]
    preview = config["preview"]
    azimuths = sorted({frame.sun_azimuth_deg for frame in frames})
    azimuth_text = "/".join(f"{value:.0f}" for value in azimuths)
    override_text = (
        " | per-frame sky overrides"
        if any(frame.sky_overrides for frame in frames)
        else ""
    )
    return (
        f"{config['run']['tag']} | {suffix} | "
        f"vfov {plan.vfov_deg:.0f} deg | "
        f"frame {plan.frame_bottom_deg:.1f}-{plan.frame_top_deg:.1f} deg | "
        f"sun az {azimuth_text} deg | "
        f"aerosol {float(sky['aerosol_density']):.2f} | "
        f"air {float(sky['air_density']):.2f} | "
        f"ozone {float(sky['ozone_density']):.2f} | "
        f"alt {float(sky['altitude_m']):.0f} m"
        f"{override_text} | "
        f"{preview['view_transform']} / {preview['display_device']}"
    )


def build_sheet(
    out_path: Path,
    entries: Sequence[tuple[str, Path]],
    title: str,
    columns: int,
) -> Path:
    """Compose a labelled contact sheet and tag it Display P3."""
    items_path = out_path.with_suffix(".tsv")
    items_path.write_text(
        "".join(f"{label}\t{path}\n" for label, path in entries), encoding="utf-8"
    )
    subprocess.run(
        [
            "bash",
            str(SCRIPTS_DIR / "contact_sheet.sh"),
            "--out",
            str(out_path),
            "--title",
            title,
            "--columns",
            str(columns),
            "--items",
            str(items_path),
        ],
        check=True,
    )
    return out_path


# --------------------------------------------------------------------------- #
# Manifest
# --------------------------------------------------------------------------- #


def blender_metadata() -> dict[str, Any]:
    """Versions and colour-management facts that affect reproducibility."""
    build_hash = getattr(bpy.app, "build_hash", None)
    if isinstance(build_hash, bytes):
        build_hash = build_hash.decode("ascii", "replace")
    return {
        "version": bpy.app.version_string,
        "build_hash": build_hash,
        "ocio_environment": os.environ.get("OCIO"),
        "factory_startup": "--factory-startup" in sys.argv,
    }


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #


def resolve_plans(
    config: Mapping[str, Any], elevations: str | None
) -> list[sky_plan.FramePlan]:
    """Resolve the configured schedule or an ad-hoc `--elevations` subset."""
    if elevations:
        return [
            sky_plan.frame_plan_for(config, elevation)
            for elevation in parse_elevations(elevations)
        ]
    return sky_plan.frame_plans(config)


def run_scene_checks(
    scene: bpy.types.Scene,
    camera: bpy.types.Object,
    sky: bpy.types.ShaderNodeTexSky,
    config: Mapping[str, Any],
    camera_plan: sky_plan.CameraPlan,
    plans: Sequence[sky_plan.FramePlan],
    scratch: Path,
) -> dict[str, Any]:
    """Run the framing and per-azimuth convention checks."""
    azimuth_checks = [
        azimuth_test(scene, camera, sky, config, camera_plan, azimuth, scratch)
        for azimuth in sorted({plan.sun_azimuth_deg for plan in plans})
    ]
    checks = {
        "framing": framing_test(scene, camera, camera_plan),
        "azimuth": azimuth_checks,
    }
    if not checks["framing"]["passed"]:
        raise RuntimeError(
            "camera framing does not match the configured frame extents: "
            f"{json.dumps(checks['framing']['samples'], indent=2)}"
        )
    failed_azimuths = [check for check in azimuth_checks if not check["passed"]]
    if failed_azimuths:
        raise RuntimeError(
            "sun azimuth convention check failed: "
            f"{json.dumps(failed_azimuths, indent=2)}"
        )
    return checks


def render_preview_pair(
    scene: bpy.types.Scene,
    run_dir: Path,
    name: str,
    width: int,
    height: int,
    exposure_ev: float,
    fixed_ev: float,
) -> tuple[Path, Path]:
    """Render the per-frame anchor and fixed-exposure review previews."""
    use_png_output(scene)
    anchor = run_dir / "preview" / "anchors" / f"{name}.png"
    render_still(scene, anchor, width, height, exposure_ev)
    fixed = run_dir / "preview" / "fixed" / f"{name}.png"
    render_still(scene, fixed, width, height, fixed_ev)
    scene.view_settings.exposure = 0.0
    return anchor, fixed


def build_manifest(
    args: argparse.Namespace,
    config: dict[str, Any],
    camera_plan: sky_plan.CameraPlan,
    checks: dict[str, Any],
    frames: Sequence[dict[str, Any]],
    sheets: Mapping[str, str],
) -> dict[str, Any]:
    """Assemble the run manifest from the rendered frames and checks."""
    return {
        "schema": SCHEMA_VERSION,
        "run": {
            "tag": config["run"]["tag"],
            "created_at": utc_now(),
            "config_path": str(repo_path(args.config)),
            "config_hash": config_digest(config),
            "generator": "scripts/render_sky.py",
        },
        "blender": blender_metadata(),
        "camera": camera_plan.as_dict(),
        "checks": checks,
        "config": config,
        "sheets": dict(sheets),
        "frames": list(frames),
        "totals": {
            "frames": len(frames),
            "master_bytes": sum(frame["master_bytes"] for frame in frames),
            "render_seconds": sum(frame["render_seconds"] for frame in frames),
        },
    }


def run_batch(
    args: argparse.Namespace,
    config: dict[str, Any],
    run_dir: Path,
) -> int:
    """Render every configured elevation, previews, sheets and manifest."""
    camera_plan = sky_plan.plan_camera(config)
    scene, camera, sky = sky_scene.build_scene(config)
    plans = resolve_plans(config, args.elevations)

    scratch = run_dir / ".scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    checks = run_scene_checks(scene, camera, sky, config, camera_plan, plans, scratch)

    preview_config = config["preview"]
    previews_enabled = bool(preview_config["enabled"]) and not args.no_previews
    width, height = sky_plan.wallpaper_size(config)
    preview_width, preview_height = preview_size(config, width, height)
    fixed_ev = float(preview_config["fixed_ev"])

    frames: list[dict[str, Any]] = []
    anchor_entries: list[tuple[str, Path]] = []
    fixed_entries: list[tuple[str, Path]] = []

    print(
        f"rendering {len(plans)} frames at {width}x{height} "
        f"({config['render']['samples']} sample(s), master color space is "
        f"Blender's working space)"
    )
    print(
        f"{'elev':>7} {'az':>5} {'ev':>7} {'mean':>11} {'p99':>11} {'max':>11} "
        f"{'step':>6} {'sec':>6} {'MB':>7}"
    )

    for frame_plan in plans:
        elevation = frame_plan.elevation_deg
        name = sky_plan.frame_name(elevation)
        sky_scene.apply_frame(sky, frame_plan)

        use_exr_output(scene, config)
        exr_path = run_dir / "exr" / f"{name}.exr"
        exr_seconds = render_still(scene, exr_path, width, height, 0.0)

        stats = load_frame_stats(exr_path)
        if stats["non_finite"]:
            raise RuntimeError(f"{exr_path.name} contains non-finite pixels")
        if stats["row_step_max"] > HORIZON_EDGE_LIMIT:
            raise RuntimeError(
                f"{exr_path.name} has a luminance step of {stats['row_step_max']:.2f} "
                "between adjacent rows; the sky texture's ground hemisphere has "
                "probably entered the frame"
            )

        exposure_ev = frame_plan.exposure_ev
        anchor_preview: Path | None = None
        fixed_preview: Path | None = None

        if previews_enabled:
            anchor_preview, fixed_preview = render_preview_pair(
                scene,
                run_dir,
                name,
                preview_width,
                preview_height,
                exposure_ev,
                fixed_ev,
            )

            anchor_entries.append(
                (
                    (
                        f"{elevation:+.1f} deg  "
                        f"az {frame_plan.sun_azimuth_deg:.0f}  "
                        f"EV {exposure_ev:+.2f}"
                    ),
                    anchor_preview,
                )
            )
            fixed_entries.append(
                (
                    (
                        f"{elevation:+.1f} deg  "
                        f"az {frame_plan.sun_azimuth_deg:.0f}  "
                        f"EV {fixed_ev:+.2f}"
                    ),
                    fixed_preview,
                )
            )

        size_mb = exr_path.stat().st_size / 1e6
        print(
            f"{elevation:>+7.1f} {frame_plan.sun_azimuth_deg:>5.0f} "
            f"{exposure_ev:>+7.2f} {stats['mean']:>11.5f} "
            f"{stats['p99']:>11.5f} {stats['max']:>11.5f} "
            f"{stats['row_step_max']:>6.3f} {exr_seconds:>6.2f} {size_mb:>7.1f}"
        )

        frames.append(
            {
                "elevation_deg": elevation,
                "sun_azimuth_deg": frame_plan.sun_azimuth_deg,
                "sky_overrides": dict(frame_plan.sky_overrides),
                "master": str(exr_path.relative_to(run_dir)),
                "master_bytes": exr_path.stat().st_size,
                "anchor_preview": (
                    str(anchor_preview.relative_to(run_dir)) if anchor_preview else None
                ),
                "fixed_preview": (
                    str(fixed_preview.relative_to(run_dir)) if fixed_preview else None
                ),
                "exposure_ev": exposure_ev,
                "preview_ev_fixed": fixed_ev,
                "suggested_ev_for_midgrey": suggested_ev_for_midgrey(stats["mean"]),
                "render_seconds": exr_seconds,
                "stats": stats,
            }
        )

    sheets: dict[str, str] = {}
    if previews_enabled and not args.skip_sheet:
        sheets["anchors"] = str(
            build_sheet(
                run_dir / "contact-sheet-anchors.png",
                anchor_entries,
                describe_look(config, camera_plan, plans, "anchor exposure"),
                columns=4,
            ).relative_to(run_dir)
        )
        sheets["fixed"] = str(
            build_sheet(
                run_dir / "contact-sheet-fixed.png",
                fixed_entries,
                describe_look(config, camera_plan, plans, f"fixed {fixed_ev:+.2f} EV"),
                columns=4,
            ).relative_to(run_dir)
        )

    manifest = build_manifest(args, config, camera_plan, checks, frames, sheets)
    write_json_atomic(run_dir / "manifest.json", manifest)
    shutil.rmtree(scratch, ignore_errors=True)

    total_mb = manifest["totals"]["master_bytes"] / 1e6
    print(
        f"\nrun {config['run']['tag']} complete: {len(frames)} masters, "
        f"{total_mb:.1f} MB, {manifest['totals']['render_seconds']:.1f} s of rendering"
    )
    print(f"manifest: {run_dir / 'manifest.json'}")
    for label, sheet in sheets.items():
        print(f"{label} sheet: {run_dir / sheet}")
    print(
        "note: preview exposures are a review aid, not the final grade; "
        "masters carry no exposure."
    )
    return 0


def parse_sweep_axes(specs: Sequence[str]) -> list[tuple[str, list[Any]]]:
    """Parse one- or two-axis `key=v1,v2` sweep arguments."""
    axes: list[tuple[str, list[Any]]] = []
    for spec in specs:
        key, _, raw = spec.partition("=")
        key = key.strip()
        if key not in SWEEP_PATHS:
            raise ValueError(
                f"cannot sweep {key!r}; allowed paths are "
                f"{', '.join(sorted(SWEEP_PATHS))}"
            )
        values = [parse_scalar(part) for part in raw.split(",") if part.strip()]
        if not values:
            raise ValueError(f"sweep axis {key!r} has no values")
        axes.append((key, values))
    if len(axes) > 2:
        raise ValueError("sweep supports at most two axes")
    return axes


def apply_sweep_values(
    config: dict[str, Any],
    axes: Sequence[tuple[str, list[Any]]],
    combination: Sequence[Any],
) -> None:
    """Write one combination of sweep values back into the live config."""
    for (key, _), value in zip(axes, combination):
        section, _, field = key.partition(".")
        config[section][field] = value


def sweep_cell_text(
    axes: Sequence[tuple[str, list[Any]]],
    combination: Sequence[Any],
) -> tuple[str, str]:
    """Return the contact-sheet label and filesystem-safe slug for one cell."""
    label = "  ".join(
        f"{key.split('.')[-1]} {value}" for (key, _), value in zip(axes, combination)
    )
    # Filenames stay ASCII and filesystem-safe; the sheet carries the label.
    slug = "_".join(
        f"{key.split('.')[-1]}-{value}" for (key, _), value in zip(axes, combination)
    ).replace(" ", "")
    return label, slug


def run_sweep(
    args: argparse.Namespace,
    config: dict[str, Any],
    run_dir: Path,
) -> int:
    """Render a one- or two-axis parameter grid as previews only."""
    axes = parse_sweep_axes(args.sweep)

    scene, camera, sky = sky_scene.build_scene(config)

    preview_width, preview_height = preview_size(
        config, *sky_plan.wallpaper_size(config)
    )
    elevation = float(args.sweep_elevation)
    base_frame_plan = sky_plan.frame_plan_for(config, elevation)
    sweeps_azimuth = any(key == "sky.sun_azimuth_deg" for key, _ in axes)
    use_png_output(scene)

    combinations = list(itertools.product(*(values for _, values in axes)))
    columns = len(axes[1][1]) if len(axes) == 2 else len(axes[0][1])

    sweep_dir = run_dir / "sweep"
    sweep_dir.mkdir(parents=True, exist_ok=True)

    entries: list[tuple[str, Path]] = []
    print(f"sweep at {elevation:+.1f} deg: {len(combinations)} cells")
    for index, combination in enumerate(combinations):
        apply_sweep_values(config, axes, combination)

        frame_plan = sky_plan.frame_plan_for(config, elevation)
        if sweeps_azimuth:
            azimuth = float(config["sky"]["sun_azimuth_deg"])
            frame_plan = sky_plan.FramePlan(
                elevation_deg=elevation,
                sun_azimuth_deg=azimuth,
                exposure_ev=frame_plan.exposure_ev,
                sky_overrides=frame_plan.sky_overrides,
                sky={**frame_plan.sky, "sun_azimuth_deg": azimuth},
            )
        camera_plan = sky_plan.plan_camera(config)
        sky_scene.apply_camera(camera_plan, camera)
        sky_scene.apply_frame(sky, frame_plan)

        # Sweeps are look-dev probes: apply the swept sky values on top of any
        # per-frame overrides so the axis still varies at an overridden frame.
        swept_sky = {
            key.partition(".")[2]: value
            for (key, _), value in zip(axes, combination)
            if key.startswith("sky.")
        }
        if swept_sky:
            sky_scene.apply_sky({**frame_plan.sky, **swept_sky}, sky)
            sky.sun_elevation = math.radians(frame_plan.elevation_deg)
            sky.sun_rotation = math.radians(frame_plan.sun_azimuth_deg)

        exposure = frame_plan.exposure_ev
        label, slug = sweep_cell_text(axes, combination)
        path = sweep_dir / f"{index:02d}_{slug}.png"
        render_still(scene, path, preview_width, preview_height, exposure)
        entries.append((f"{label}", path))
        print(f"  {label}  ->  {path.name}")

    azimuth_note = (
        "" if sweeps_azimuth else f"sun az {base_frame_plan.sun_azimuth_deg:.0f} deg | "
    )
    sheet = build_sheet(
        run_dir / "sweep.png",
        entries,
        f"{config['run']['tag']} | sweep at {elevation:+.1f} deg | "
        + azimuth_note
        + " | ".join(f"{key} in {values}" for key, values in axes),
        columns=columns,
    )
    print(f"sweep sheet: {sheet}")
    return 0


def write_approval(run_dir: Path) -> int:
    """Record human sign-off for a reviewed run."""
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"no manifest to approve at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    approval = {
        "tag": manifest["run"]["tag"],
        "config_hash": manifest["run"]["config_hash"],
        "approved_at": utc_now(),
        "frames": len(manifest["frames"]),
    }
    write_json_atomic(run_dir / "APPROVED", approval)
    print(f"approved run {approval['tag']} ({approval['config_hash']})")
    return 0


def main() -> int:
    """Dispatch to approval, sweep or full batch."""
    args = parse_args(script_argv())
    config_path = repo_path(args.config)
    config = sky_plan.load_config(config_path)

    if args.tag:
        config["run"]["tag"] = args.tag
    run_dir = repo_path(config["run"]["out_dir"]) / str(config["run"]["tag"])

    if args.approve:
        return write_approval(run_dir)

    if args.sweep:
        return run_sweep(args, config, run_dir)

    manifest_path = run_dir / "manifest.json"
    if manifest_path.exists() and not args.force:
        raise RuntimeError(
            f"{manifest_path} already exists. Runs are never overwritten so a "
            "reviewed look stays on disk; pass a new --tag (or --force to "
            "deliberately replace it)."
        )

    return run_batch(args, config, run_dir)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        # Blender only surfaces the exit code, so print the reason first.
        print(f"render_sky.py failed: {error}", file=sys.stderr)
        raise
