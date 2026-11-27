#!/usr/bin/env python3
"""Composite a deterministic star field into the graded night frames.

Runs after `grade_sky.py` and before `dither_pngs.py`:

    uv run --with numpy python3 scripts/add_stars.py --run out/run-01

The star catalog is generated once from `stars.seed`, so positions are
identical at every solar altitude. Each frame receives the same layer scaled by
a smoothstep fade between the configured start and full elevations. The layer
is added in display space, matching the reference canvas `lighter` blend.

Writes to `<run>/png-stars/` and records the resolved settings, catalog hash
and per-frame fade in `<run>/stars.json`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import png_io  # noqa: E402
import stars  # noqa: E402
from png_util import png_header  # noqa: E402

SCHEMA_VERSION = 1


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse star-compositing flags."""
    parser = argparse.ArgumentParser(
        prog="add_stars.py",
        description="Composite a night star field into graded sky PNGs.",
    )
    parser.add_argument("--run", required=True, help="run directory with grade.json")
    parser.add_argument(
        "--elevations",
        help="comma-separated subset to process, e.g. '-24,-18,-12'",
    )
    parser.add_argument(
        "--out-dir",
        help="output directory (default: <run>/png-stars)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace existing PNGs in the output directory",
    )
    return parser.parse_args(argv)


def repo_path(value: str | Path) -> Path:
    """Resolve a path relative to the repository root."""
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def relative_path(path: Path, base: Path) -> str:
    """Return `path` relative to `base` when possible."""
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


def load_json(path: Path) -> dict[str, Any]:
    """Read a JSON object from disk."""
    if not path.exists():
        raise SystemExit(f"no {path.name} at {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def select_frames(
    frames: Sequence[dict[str, Any]], elevations: str | None
) -> list[dict[str, Any]]:
    """Restrict the frame set to the requested solar elevations."""
    if not elevations:
        return sorted(frames, key=lambda frame: frame["elevation_deg"])
    wanted = [float(part) for part in elevations.split(",") if part.strip()]
    by_elevation = {frame["elevation_deg"]: frame for frame in frames}
    missing = [value for value in wanted if value not in by_elevation]
    if missing:
        raise SystemExit(f"no graded frame at elevation(s): {sorted(missing)}")
    return sorted(
        (by_elevation[value] for value in wanted),
        key=lambda frame: frame["elevation_deg"],
    )


def verify_png(path: Path, width: int, height: int) -> dict[str, Any]:
    """Confirm a frame is the expected 16-bit Display P3 RGB PNG."""
    header = png_header(path)
    if header["width"] != width or header["height"] != height:
        raise RuntimeError(
            f"{path} is {header['width']}x{header['height']}, "
            f"expected {width}x{height}"
        )
    if header["bit_depth"] != 16:
        raise RuntimeError(f"{path} stores {header['bit_depth']} bits per sample")
    if header["color_type"] != 2:
        raise RuntimeError(
            f"{path} has PNG colour type {header['color_type']}, expected 2"
        )
    if not header["has_iccp"]:
        raise RuntimeError(f"{path} carries no ICC profile")
    return header


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Write pretty JSON via a temporary file so a failure leaves no half file."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def self_check(settings: dict[str, Any]) -> None:
    """Check the fade endpoints and colour model before touching any frames."""
    start = float(settings["fade"]["start_elevation_deg"])
    full = float(settings["fade"]["full_elevation_deg"])
    if stars.fade_factor(start, settings) != 0.0:
        raise RuntimeError("fade at the start elevation is not zero")
    if stars.fade_factor(full, settings) != 1.0:
        raise RuntimeError("fade at the full elevation is not one")

    warm = stars.blackbody_linear_p3(np.array([3000.0]))[0]
    neutral = stars.blackbody_linear_p3(np.array([6500.0]))[0]
    blue = stars.blackbody_linear_p3(np.array([10000.0]))[0]
    if not np.all(np.isfinite(np.concatenate([warm, neutral, blue]))):
        raise RuntimeError("blackbody colour model produced a non-finite value")
    if not warm[0] > warm[2] or not blue[2] > blue[0]:
        raise RuntimeError("blackbody colour model is not warm-to-blue")
    if float(neutral.max() - neutral.min()) > 0.15:
        raise RuntimeError("6500 K is not close to neutral")


def main(argv: Sequence[str]) -> int:
    """Composite stars into every requested frame and write stars.json."""
    args = parse_args(argv)
    run_dir = repo_path(args.run)
    manifest = load_json(run_dir / "manifest.json")
    grade = load_json(run_dir / "grade.json")

    settings = stars.resolve_settings(manifest["config"])
    if not bool(settings["enabled"]):
        print("stars are disabled in this run; nothing to do")
        return 0
    stars.validate_settings(settings)
    self_check(settings)

    frames = select_frames(grade["frames"], args.elevations)
    width = int(grade["output"]["width"])
    height = int(grade["output"]["height"])

    output_dir = repo_path(args.out_dir) if args.out_dir else run_dir / "png-stars"
    if output_dir.resolve() == (run_dir / "png").resolve():
        raise SystemExit("--out-dir must not overwrite the graded png/ directory")
    if output_dir.exists() and any(output_dir.glob("*.png")) and not args.force:
        raise SystemExit(
            f"{output_dir} already holds PNGs; pass --force to replace them"
        )
    output_dir.mkdir(parents=True, exist_ok=True)

    catalog = stars.sample_catalog(width, height, settings)
    layer = stars.build_star_layer(catalog, width, height, settings)
    if not np.any(layer):
        raise RuntimeError("star layer is empty; check stars.count and settings")

    records: list[dict[str, Any]] = []
    print(
        f"adding {catalog.x.size} stars to {len(frames)} frames "
        f"at {width}x{height} -> {output_dir}"
    )
    print(f"{'elev':>7} {'fade':>6} {'max add':>9} {'clipped':>8} {'bytes':>10}")

    for frame in frames:
        elevation = float(frame["elevation_deg"])
        fade = stars.fade_factor(elevation, settings)
        source = run_dir / frame["file"]
        destination = output_dir / source.name
        verify_png(source, width, height)

        if fade <= 0.0:
            shutil.copyfile(source, destination)
            max_added = 0.0
            clipped = 0
            stars_visible = 0
        else:
            pixels = png_io.read_rgb16(source, width, height)
            added = layer * np.float32(fade * png_io.CODE_16BIT_MAX)
            composite = pixels.astype(np.float32) + added
            max_added = float(added.max())
            clipped = int((composite > png_io.CODE_16BIT_MAX).sum())
            composite = np.rint(np.clip(composite, 0, png_io.CODE_16BIT_MAX)).astype(
                np.int32
            )
            png_io.write_rgb16(destination, composite)
            stars_visible = int(catalog.x.size)

        verify_png(destination, width, height)
        size = destination.stat().st_size
        records.append(
            {
                "elevation_deg": elevation,
                "fade": fade,
                "source": relative_path(source, run_dir),
                "file": relative_path(destination, run_dir),
                "stars_visible": stars_visible,
                "max_added_code": max_added,
                "clipped_values": clipped,
                "bytes": size,
            }
        )
        print(
            f"{elevation:>+7.1f} {fade:>6.3f} {max_added:>9.0f} "
            f"{clipped:>8d} {size:>10,}"
        )

    payload = {
        "schema": SCHEMA_VERSION,
        "run": manifest["run"],
        "settings": settings,
        "output": {
            "width": width,
            "height": height,
            "directory": relative_path(output_dir, run_dir),
        },
        "catalog": {
            "count": int(catalog.x.size),
            "seed": int(settings["seed"]),
            "sha256": stars.catalog_digest(catalog),
            **stars.catalog_summary(catalog),
        },
        "frames": records,
    }
    destination = run_dir / "stars.json"
    write_json_atomic(destination, payload)

    print(
        f"\nwrote {len(records)} frames to {output_dir}\n"
        f"catalog hash: {payload['catalog']['sha256']}\n"
        f"star manifest: {destination}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
