"""Grade approved sky masters into display-referred 16-bit PNGs.

Runs inside Blender because the AgX / Display P3 view transform lives in
Blender's OCIO config; doing it here keeps the grade identical to the previews
that were signed off.

    blender -b --factory-startup --python-exit-code 1 -P scripts/grade_sky.py -- \
        --run out/delivery-2560x1664 [--elevations +20,0,-18] [--force]

The exposure for each frame comes from `exposure_ev` in the run's manifest, so
the graded output and the approved contact sheet can never drift apart without
the manifest changing too.

When the run's config has a `glare` block, the grade also composites a subtle
solar glow before the display transform. The source position comes from the
recorded camera and each frame's sun position, and the effect fades out below
the horizon and beyond the frame edge. Because the compositing happens in
scene-linear space, the per-frame exposure still applies exactly once.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import bpy
import numpy as np

# Blender runs `-P` files without adding their directory to sys.path, so the
# sibling modules below are not importable until it is.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import glare
import glare_scene
import sky_scene
from color import LUMA_WEIGHTS
from pipeline import (
    SCRIPTS_DIR,
    load_json,
    repo_path,
    script_argv,
    select_frames,
    write_json_atomic,
)
from png_util import png_header

SCHEMA_VERSION = 2
PNG_BIT_DEPTH = 16


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse grading flags."""
    parser = argparse.ArgumentParser(
        prog="grade_sky.py",
        description="Grade sky masters to 16-bit Display P3 PNGs.",
    )
    parser.add_argument("--run", required=True, help="run directory with manifest.json")
    parser.add_argument(
        "--elevations",
        help="comma-separated subset to grade, e.g. '+20,0,-18'",
    )
    parser.add_argument(
        "--glare-config",
        help="JSON file supplying the `glare` block for this grade only, so the "
        "effect can be tuned without rendering new masters (default: the "
        "config snapshot in the run's manifest)",
    )
    parser.add_argument(
        "--sheet",
        help="also write a labelled contact sheet of the graded frames to this path",
    )
    parser.add_argument("--force", action="store_true")
    return parser.parse_args(argv)


def configure_output(scene: bpy.types.Scene, config: Mapping[str, Any]) -> None:
    """Match the signed-off preview transform and write 16-bit 4:4:4 PNGs."""
    preview = config["preview"]
    scene.display_settings.display_device = preview["display_device"]
    scene.view_settings.view_transform = preview["view_transform"]
    scene.view_settings.look = preview["look"]
    scene.view_settings.gamma = float(preview["gamma"])

    render = scene.render
    render.resolution_percentage = 100
    render.use_file_extension = True
    settings = render.image_settings
    settings.file_format = "PNG"
    settings.color_mode = "RGB"
    settings.color_depth = str(PNG_BIT_DEPTH)
    settings.compression = 15


def load_glare_settings(
    args: argparse.Namespace, manifest: Mapping[str, Any]
) -> tuple[dict[str, Any], str]:
    """Resolve the glare settings and say where they came from.

    Without `--glare-config` the run's recorded config is authoritative, so a
    graded frame always matches the masters it came from. The tuning file is an
    explicit override: it may hold a full config or just the `glare` block, and
    it enables the effect unless it says otherwise.
    """
    if not args.glare_config:
        return glare.resolve_settings(manifest["config"]), "manifest"

    path = repo_path(args.glare_config)
    payload = load_json(path)
    block = payload.get("glare", payload)
    if not isinstance(block, Mapping):
        raise TypeError(f"{path} does not hold a glare block")
    settings = glare.resolve_settings({"glare": {"enabled": True, **block}})
    glare.validate_settings(settings)
    return settings, str(path)


def reset_render_state(scene: bpy.types.Scene, width: int, height: int) -> None:
    """Undo the glare pass's padded canvas so `image.save_render` sees the frame."""
    render = scene.render
    render.use_border = False
    render.use_crop_to_border = False
    render.resolution_x = width
    render.resolution_y = height


def load_image(path: Path) -> bpy.types.Image:
    """Load an image from disk without reusing an existing datablock."""
    return bpy.data.images.load(str(path), check_existing=False)


def measure_png(path: Path) -> dict[str, Any]:
    """Reload a graded PNG and report the properties the handoff depends on."""
    header = png_header(path)
    image = load_image(path)
    try:
        width, height = image.size
        buffer = np.empty(width * height * image.channels, dtype=np.float32)
        image.pixels.foreach_get(buffer)
        pixels = buffer.reshape(height, width, image.channels)[:, :, :3]
        luma = pixels @ LUMA_WEIGHTS
        return {
            **header,
            "colorspace": image.colorspace_settings.name,
            "mean": float(luma.mean()),
            "max": float(luma.max()),
            "white_clip_fraction": float((pixels >= 0.999).mean()),
            "black_clip_fraction": float((pixels <= 0.001).mean()),
        }
    finally:
        bpy.data.images.remove(image)


def grade_frame(
    scene: bpy.types.Scene,
    source: Path,
    destination: Path,
    exposure: float,
) -> None:
    """Apply `exposure` and the display transform, then write one PNG."""
    scene.view_settings.exposure = float(exposure)
    image = load_image(source)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        image.save_render(str(destination), scene=scene)
    finally:
        bpy.data.images.remove(image)


def frame_glare_record(
    projection: glare.SunProjection,
    weight: float,
    composited: bool,
) -> dict[str, Any]:
    """Per-frame glare bookkeeping for `grade.json`."""
    return {
        "weight": round(weight, 6),
        "composited": composited,
        "ndc": {
            "x": round(projection.ndc_x, 6),
            "y": round(projection.ndc_y, 6),
        },
        "outside_px": round(projection.outside_px, 3),
    }


def write_contact_sheet(
    run_dir: Path,
    graded: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    glare_settings: Mapping[str, Any],
    glare_source: str,
    destination: Path,
) -> None:
    """Write a labelled contact sheet of the graded frames at preview size.

    Grading is the only stage that sees the glare, so the render stage's sheets
    cannot show it. This reuses the same shell tool at `preview.max_size` so the
    effect can be reviewed without opening 2560 px frames one at a time.
    """
    max_size = int(config["preview"]["max_size"])
    destination.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as scratch:
        scratch_dir = Path(scratch)
        lines: list[str] = []
        for entry in graded:
            source = run_dir / entry["file"]
            tile = scratch_dir / source.name
            subprocess.run(
                ["magick", str(source), "-resize", f"{max_size}x>", str(tile)],
                check=True,
                capture_output=True,
            )
            label = f"{entry['elevation_deg']:+.1f} deg  EV {entry['ev']:+.2f}"
            if "glare" in entry:
                label += f"  glare {entry['glare']['weight']:.2f}"
            lines.append(f"{label}\t{tile}\n")

        items_path = scratch_dir / "items.tsv"
        items_path.write_text("".join(lines), encoding="utf-8")

        if glare_settings["enabled"]:
            source_label = (
                "run manifest"
                if glare_source == "manifest"
                else Path(glare_source).name
            )
            glare_label = (
                f"glare fog {glare_settings['fog']['strength']:.2f} / "
                f"streaks {glare_settings['streaks']['strength']:.2f} "
                f"from {source_label}"
            )
        else:
            glare_label = "glare off"
        title = f"{run_dir.name} | {glare_label} | graded, AgX / Display P3"

        result = subprocess.run(
            [
                "bash",
                str(SCRIPTS_DIR / "contact_sheet.sh"),
                "--out",
                str(destination),
                "--items",
                str(items_path),
                "--title",
                title,
                "--columns",
                "4",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"contact sheet failed: {(result.stderr or result.stdout).strip()}"
            )
        print(result.stdout.strip())


def main() -> int:
    """Grade every requested frame and write grade.json."""
    args = parse_args(script_argv())
    run_dir = repo_path(args.run)
    manifest = load_json(run_dir / "manifest.json")
    config = manifest["config"]
    preview = config["preview"]
    camera = manifest["camera"]

    try:
        frames = select_frames(manifest["frames"], args.elevations)
    except ValueError as error:
        raise RuntimeError(str(error)) from error

    glare_settings, glare_source = load_glare_settings(args, manifest)
    glare_enabled = glare.has_visible_layer(glare_settings)

    png_dir = run_dir / "png"
    if png_dir.exists() and any(png_dir.glob("*.png")) and not args.force:
        raise RuntimeError(
            f"{png_dir} already holds graded PNGs; pass --force to replace them"
        )

    scene = bpy.context.scene
    configure_output(scene, config)

    width, height = sky_scene.wallpaper_size(config)
    padding = glare.padding_px(glare_settings, camera, height)
    source_radius_px = glare.source_radius_px(glare_settings, camera, height)
    compositor: glare_scene.SolarGlareCompositor | None = None

    graded: list[dict[str, Any]] = []
    print(f"grading {len(frames)} frames -> {png_dir}")
    if glare_enabled:
        print(
            f"glare: fog {glare_settings['fog']['strength']:.2f} / streaks "
            f"{glare_settings['streaks']['strength']:.2f}, source "
            f"{glare_settings['source']['sigma_deg']:.2f} deg, from {glare_source}"
        )
    elif glare_settings["enabled"]:
        print("glare: enabled but every layer is at zero strength; skipping")
    else:
        print("glare: disabled")
    header = f"{'elev':>7} {'ev':>7} {'size':>12} {'mean':>7} {'max':>7} {'clip':>7}"
    if glare_settings["enabled"]:
        header += f" {'glare':>6}"
    print(header)

    for frame in frames:
        source = run_dir / frame["master"]
        destination = png_dir / f"{Path(frame['master']).stem}.png"
        # Schema 2 runs stored the same value as `preview_ev_anchors`.
        exposure = float(
            frame["exposure_ev"]
            if "exposure_ev" in frame
            else frame["preview_ev_anchors"]
        )
        elevation = float(frame["elevation_deg"])
        azimuth = float(frame.get("sun_azimuth_deg", config["sky"]["sun_azimuth_deg"]))
        projection = glare.project_sun(camera, azimuth, elevation, width, height)
        weight = (
            glare.frame_weight(projection, elevation, glare_settings, height)
            if glare_settings["enabled"]
            else 0.0
        )

        scene.view_settings.exposure = exposure
        composited = False
        if glare_enabled and weight > 0.0:
            if compositor is None:
                compositor = glare_scene.SolarGlareCompositor(
                    scene, glare_settings, camera, width, height
                )
            compositor.render(source, destination, projection, weight)
            composited = True
        else:
            if compositor is not None:
                reset_render_state(scene, width, height)
            grade_frame(scene, source, destination, exposure)

        stats = measure_png(destination)
        entry = {
            "elevation_deg": frame["elevation_deg"],
            "sun_azimuth_deg": frame["sun_azimuth_deg"],
            "ev": exposure,
            "file": str(destination.relative_to(run_dir)),
            "bytes": destination.stat().st_size,
            **stats,
        }
        if glare_settings["enabled"]:
            entry["glare"] = frame_glare_record(projection, weight, composited)
        graded.append(entry)

        line = (
            f"{frame['elevation_deg']:>+7.1f} {exposure:>+7.2f} "
            f"{stats['width']}x{stats['height']:<6} {stats['mean']:>7.4f} "
            f"{stats['max']:>7.4f} {stats['white_clip_fraction']:>7.4f}"
        )
        if glare_settings["enabled"]:
            line += f" {weight:>6.3f}"
        print(line)

    for entry in graded:
        if entry["bit_depth"] != PNG_BIT_DEPTH:
            raise RuntimeError(
                f"{entry['file']} stores {entry['bit_depth']} bits per sample, "
                f"expected {PNG_BIT_DEPTH}"
            )
        if entry["color_type"] != 2:
            raise RuntimeError(
                f"{entry['file']} has PNG colour type {entry['color_type']}, "
                "expected 2 (truecolour RGB)"
            )
        if not entry["has_iccp"]:
            raise RuntimeError(f"{entry['file']} carries no ICC profile")
        if (entry["width"], entry["height"]) != (width, height):
            raise RuntimeError(
                f"{entry['file']} is {entry['width']}x{entry['height']}, "
                f"expected {width}x{height}"
            )

    payload = {
        "schema": SCHEMA_VERSION,
        "run": manifest["run"],
        "camera": manifest["camera"],
        "display": {
            "device": preview["display_device"],
            "view_transform": preview["view_transform"],
            "look": preview["look"],
            "gamma": preview["gamma"],
        },
        "output": {
            "format": "PNG",
            "bit_depth": PNG_BIT_DEPTH,
            "color_mode": "RGB",
            "width": width,
            "height": height,
        },
        "glare": {
            "enabled": bool(glare_settings["enabled"]),
            "applied": glare_enabled,
            "source": glare_source,
            "settings": glare_settings,
            "padding_px": padding,
            "source_radius_px": round(source_radius_px, 3),
            "canvas": {
                "width": width + 2 * padding,
                "height": height + 2 * padding,
            },
            "canvas_precision": "FULL",
            "canvas_device": "CPU",
        },
        "frames": graded,
    }
    destination = run_dir / "grade.json"
    write_json_atomic(destination, payload)

    if args.sheet:
        write_contact_sheet(
            run_dir,
            graded,
            config,
            glare_settings,
            glare_source,
            repo_path(args.sheet),
        )

    total_mb = sum(entry["bytes"] for entry in graded) / 1e6
    print(f"\nwrote {len(graded)} PNGs, {total_mb:.1f} MB")
    print(f"grade manifest: {destination}")
    print(f"graded frames: {png_dir}")
    print(
        "to update the wallpaper, re-run: add_stars.py --force, dither_pngs.py, "
        "build_wallpaper.py"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        # Blender only surfaces the exit code, so print the reason first.
        print(f"grade_sky.py failed: {error}", file=sys.stderr)
        raise
