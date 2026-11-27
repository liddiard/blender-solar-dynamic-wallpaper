"""Grade approved sky masters into display-referred 16-bit PNGs.

Runs inside Blender because the AgX / Display P3 view transform lives in
Blender's OCIO config; doing it here keeps the grade identical to the previews
that were signed off.

    blender -b --factory-startup --python-exit-code 1 -P scripts/grade_sky.py -- \
        --run out/delivery-2560x1664 [--elevations +20,0,-18] [--force]

The exposure for each frame comes from `preview_ev_anchors` in the run's
manifest, so the graded output and the approved contact sheet can never drift
apart without the manifest changing too.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bpy  # noqa: E402

import sky_scene  # noqa: E402
from png_util import png_header  # noqa: E402

SCHEMA_VERSION = 1
PNG_BIT_DEPTH = 16
LUMA_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def script_argv() -> list[str]:
    """Arguments after the `--` separator Blender uses."""
    return sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []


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
    parser.add_argument("--force", action="store_true")
    return parser.parse_args(argv)


def repo_path(value: str | Path) -> Path:
    """Resolve a path relative to the repository root."""
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def configure_output(scene: bpy.types.Scene, config: Mapping[str, Any]) -> None:
    """Match the signed-off preview transform and write 16-bit 4:4:4 PNGs."""
    preview = config["preview"]
    scene.display_settings.display_device = preview["display_device"]
    scene.view_settings.view_transform = preview["view_transform"]
    scene.view_settings.look = preview["look"]
    scene.view_settings.gamma = float(preview["gamma"])

    settings = scene.render.image_settings
    settings.file_format = "PNG"
    settings.color_mode = "RGB"
    settings.color_depth = str(PNG_BIT_DEPTH)
    settings.compression = 15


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


def main() -> int:
    """Grade every requested frame and write grade.json."""
    args = parse_args(script_argv())
    run_dir = repo_path(args.run)
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"no manifest at {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    config = manifest["config"]
    preview = config["preview"]

    frames = manifest["frames"]
    if args.elevations:
        wanted = [float(part) for part in args.elevations.split(",") if part.strip()]
        frames = [frame for frame in frames if frame["elevation_deg"] in wanted]
        missing = set(wanted) - {frame["elevation_deg"] for frame in frames}
        if missing:
            raise RuntimeError(f"no such elevations in this run: {sorted(missing)}")

    png_dir = run_dir / "png"
    if png_dir.exists() and any(png_dir.glob("*.png")) and not args.force:
        raise RuntimeError(
            f"{png_dir} already holds graded PNGs; pass --force to replace them"
        )

    scene = bpy.context.scene
    configure_output(scene, config)

    graded: list[dict[str, Any]] = []
    print(f"grading {len(frames)} frames -> {png_dir}")
    print(f"{'elev':>7} {'ev':>7} {'size':>12} {'mean':>7} {'max':>7} {'clip':>7}")
    for frame in frames:
        source = run_dir / frame["master"]
        destination = png_dir / f"{Path(frame['master']).stem}.png"
        exposure = float(frame["preview_ev_anchors"])
        grade_frame(scene, source, destination, exposure)

        stats = measure_png(destination)
        graded.append(
            {
                "elevation_deg": frame["elevation_deg"],
                "sun_azimuth_deg": frame["sun_azimuth_deg"],
                "ev": exposure,
                "file": str(destination.relative_to(run_dir)),
                "bytes": destination.stat().st_size,
                **stats,
            }
        )
        print(
            f"{frame['elevation_deg']:>+7.1f} {exposure:>+7.2f} "
            f"{stats['width']}x{stats['height']:<6} {stats['mean']:>7.4f} "
            f"{stats['max']:>7.4f} {stats['white_clip_fraction']:>7.4f}"
        )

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

    width, height = sky_scene.wallpaper_size(config)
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
        "frames": graded,
    }
    destination = run_dir / "grade.json"
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)

    total_mb = sum(entry["bytes"] for entry in graded) / 1e6
    print(f"\nwrote {len(graded)} PNGs, {total_mb:.1f} MB")
    print(f"grade manifest: {destination}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        # Blender only surfaces the exit code, so print the reason first.
        print(f"grade_sky.py failed: {error}", file=sys.stderr)
        raise
