#!/usr/bin/env python3
"""Add fine monochrome dither to graded PNGs before wallpaper packaging.

The dither has to happen in display space: that is where the HEIC's bit depth
quantizes the smooth sky gradient, so noise added earlier (in scene-linear)
would be remapped unevenly by the AgX curve.

Noise is triangular (TPDF) and identical across the three channels, so it reads
as fine grain on a sky rather than colour speckle. Amplitude is expressed in
units of a single 8-bit code step, because that is the quantization the desktop
compositor is most likely to apply after decoding the 10-bit HEIC:

    0.5  -> +/- half an 8-bit step
    1.0  -> textbook TPDF dither for 8-bit output

    python3 scripts/dither_pngs.py --run out/delivery-2560x1664 --amplitude-lsb8 0.8

Writes to `<run>/png-dithered/` and records the settings in `dither.json`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from png_util import png_header  # noqa: E402

DISPLAY_P3_PROFILE = "/System/Library/ColorSync/Profiles/Display P3.icc"
CODE_16BIT_MAX = 65535
# One 8-bit code step expressed in 16-bit units.
CODE_STEP_8BIT = CODE_16BIT_MAX / 255.0


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse dithering flags."""
    parser = argparse.ArgumentParser(
        prog="dither_pngs.py",
        description="Add TPDF dither to graded Display P3 PNGs.",
    )
    parser.add_argument("--run", required=True, help="run directory with grade.json")
    parser.add_argument(
        "--amplitude-lsb8",
        type=float,
        help="dither amplitude in 8-bit code steps (default: from config, else 0.8)",
    )
    parser.add_argument("--seed", type=int, help="noise seed (default: from config)")
    parser.add_argument(
        "--grain",
        type=int,
        help="noise cell size in pixels (default: from config, else 1); larger "
        "cells cost the encoder far fewer bits for the same amplitude",
    )
    parser.add_argument("--out-dir", help="output directory (default: png-dithered)")
    return parser.parse_args(argv)


def repo_path(value: str | Path) -> Path:
    """Resolve a path relative to the repository root."""
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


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
    return np.frombuffer(result.stdout, dtype=">u2").astype(np.int32).reshape(
        height, width, 3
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
            str(path),
        ],
        input=payload,
        check=True,
    )


def tpdf_noise(
    height: int,
    width: int,
    amplitude: float,
    generator: np.random.Generator,
    grain: int = 1,
) -> np.ndarray:
    """Triangular noise with peak `amplitude`, shared across channels.

    `grain` generates the noise on a coarser grid and repeats it, which keeps the
    band-breaking amplitude while giving the HEVC encoder far less entropy to
    store.
    """
    step = max(1, int(grain))
    cells_h = (height + step - 1) // step
    cells_w = (width + step - 1) // step
    two_uniforms = generator.random((cells_h, cells_w), dtype=np.float64)
    two_uniforms += generator.random((cells_h, cells_w), dtype=np.float64)
    coarse = (two_uniforms - 1.0) * amplitude
    if step == 1:
        return coarse
    return np.repeat(np.repeat(coarse, step, axis=0), step, axis=1)[:height, :width]


def main(argv: Sequence[str]) -> int:
    """Dither every graded frame and write dither.json."""
    args = parse_args(argv)
    run_dir = repo_path(args.run)
    grade_path = run_dir / "grade.json"
    if not grade_path.exists():
        raise SystemExit(f"no grade.json in {run_dir}; run grade_sky.py first")
    grade = json.loads(grade_path.read_text(encoding="utf-8"))

    settings = (
        json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["config"]
        .get("delivery", {})
        .get("dither", {})
    )
    amplitude_lsb8 = (
        args.amplitude_lsb8
        if args.amplitude_lsb8 is not None
        else float(settings.get("amplitude_lsb8", 0.8))
    )
    seed = args.seed if args.seed is not None else int(settings.get("seed", 0))
    grain = args.grain if args.grain is not None else int(settings.get("grain", 1))

    if amplitude_lsb8 <= 0.0:
        raise SystemExit("--amplitude-lsb8 must be greater than zero")
    if amplitude_lsb8 > 3.0:
        raise SystemExit("--amplitude-lsb8 above 3.0 would be visible as noise")

    output_dir = repo_path(args.out_dir) if args.out_dir else run_dir / "png-dithered"
    output_dir.mkdir(parents=True, exist_ok=True)

    amplitude = amplitude_lsb8 * CODE_STEP_8BIT
    generator = np.random.default_rng(seed)
    source_dir = run_dir / "png"

    records: list[dict[str, Any]] = []
    print(
        f"dithering {len(grade['frames'])} frames: amplitude "
        f"{amplitude_lsb8:.2f} LSB8 = +/-{amplitude:.1f} of 65535, seed {seed}"
    )
    print(f"{'elev':>7} {'rms diff':>10} {'clipped':>8} {'bytes':>10}")

    for frame in grade["frames"]:
        source = source_dir / Path(frame["file"]).name
        header = png_header(source)
        width, height = header["width"], header["height"]

        pixels = read_rgb16(source, width, height)
        noise = tpdf_noise(height, width, amplitude, generator, grain)[:, :, None]
        dithered = pixels + noise

        clipped = int(((dithered < 0) | (dithered > CODE_16BIT_MAX)).sum())
        write_rgb16(output_dir / source.name, dithered)

        written = png_header(output_dir / source.name)
        if written["bit_depth"] != 16 or not written["has_iccp"]:
            raise RuntimeError(f"{source.name} lost its 16-bit encoding or profile")

        # Re-read both to measure exactly what changed.
        after = read_rgb16(output_dir / source.name, width, height)
        difference = (after - pixels).astype(np.float64)
        rms_lsb8 = float(np.sqrt((difference**2).mean())) / CODE_STEP_8BIT

        records.append(
            {
                "elevation_deg": frame["elevation_deg"],
                "file": str((output_dir / source.name).relative_to(run_dir)),
                "rms_lsb8": rms_lsb8,
                "clipped_pixels": clipped,
                "bytes": (output_dir / source.name).stat().st_size,
            }
        )
        print(
            f"{frame['elevation_deg']:>+7.1f} {rms_lsb8:>10.3f} "
            f"{clipped:>8d} {(output_dir / source.name).stat().st_size:>10,}"
        )

    payload = {
        "run": grade["run"],
        "source_dir": str(source_dir.relative_to(run_dir)),
        "output_dir": str(output_dir.relative_to(run_dir)),
        "amplitude_lsb8": amplitude_lsb8,
        "amplitude_16bit": amplitude,
        "seed": seed,
        "noise": "tpdf-monochrome",
        "grain": grain,
        "frames": records,
    }
    temporary = run_dir / "dither.json.tmp"
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(run_dir / "dither.json")

    print(f"\nwrote {len(records)} dithered PNGs to {output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
