#!/usr/bin/env python3
"""Package graded PNGs into a macOS solar dynamic wallpaper.

Builds the wallpapper manifest from the run's grade.json, calls wallpapper, then
verifies the finished HEIC: dimensions, colour signalling, item count, the
embedded solar metadata, and how far the decoded items drift from the source
PNGs.

    uv run python scripts/build_wallpaper.py --run out/delivery-2560x1664
    uv run python scripts/build_wallpaper.py --run out/delivery-2560x1664 \
        --elevations +20,0,-18 --output out/test-3frame.heic
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# A lossy 10-bit HEVC round trip should sit far below this; anything higher means
# a frame is being compared against the wrong item or the grade was lost.
MAX_ROUNDTRIP_RMSE = 0.02

# How densely to sample compass directions when publishing the solar nodes.
# See `solar_azimuths()` for why the nodes are sampled at all.
SOLAR_AZIMUTH_STEP_DEG = 45


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse packaging flags."""
    parser = argparse.ArgumentParser(
        prog="build_wallpaper.py",
        description="Package graded sky PNGs into a solar dynamic wallpaper.",
    )
    parser.add_argument("--run", required=True, help="run directory with grade.json")
    parser.add_argument(
        "--elevations",
        help="comma-separated subset to package, e.g. '+20,0,-18'",
    )
    parser.add_argument("--output", help="output .heic path")
    parser.add_argument(
        "--png-dir",
        help="directory of PNGs to package (default: <run>/png-dithered, "
        "<run>/png-stars, or <run>/png, whichever exists first)",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="skip decoding the HEIC back for comparison",
    )
    return parser.parse_args(argv)


def repo_path(value: str | Path) -> Path:
    """Resolve a path relative to the repository root."""
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def load_grade(run_dir: Path) -> dict[str, Any]:
    """Read the grade manifest written by grade_sky.py."""
    path = run_dir / "grade.json"
    if not path.exists():
        raise SystemExit(f"no grade.json in {run_dir}; run grade_sky.py first")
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
        (by_elevation[value] for value in wanted), key=lambda f: f["elevation_deg"]
    )


def solar_azimuths(step: int = SOLAR_AZIMUTH_STEP_DEG) -> list[float]:
    """Return a full ring of compass directions, `step` degrees apart.

    macOS shows the node whose (altitude, azimuth) is nearest the real sun. The
    render deliberately holds the sun at one azimuth for the whole day, so a
    single node per altitude sits far from the real sun's azimuth all day and
    the nearest node degenerates into "the brightest frame". Publishing every
    frame at a ring of azimuths takes azimuth out of the distance calculation:
    whichever direction the sun is in, the closest node is the one at the sun's
    altitude. Wallpapper deduplicates repeated file names, so the ring costs
    metadata only - the HEIC still holds one image per altitude.
    """
    if not 0 < step <= 180 or 360 % step:
        raise ValueError(f"azimuth step must divide 360, got {step}")
    return [float(azimuth) for azimuth in range(0, 360, step)]


def write_wallpapper_manifest(png_dir: Path, frames: Sequence[dict[str, Any]]) -> Path:
    """Write the solar-mode manifest wallpapper expects.

    Frames are listed brightest-first and the brightest frame is the primary,
    so item 0 is the light reference macOS uses when a single static frame is
    needed.

    Each frame is published once per azimuth in `solar_azimuths()`. Repeated
    file names collapse to a single image, so `si` carries the coverage while
    the file keeps `len(frames)` images.

    No light/dark variants are published: wallpapper resolves their indices
    against manifest positions rather than image indices, which only holds when
    every image appears exactly once.
    """
    ordered = sorted(frames, key=lambda frame: frame["elevation_deg"], reverse=True)
    entries = []
    for frame in ordered:
        for azimuth in solar_azimuths():
            entries.append(
                {
                    "fileName": Path(frame["file"]).name,
                    "altitude": round(float(frame["elevation_deg"]), 3),
                    "azimuth": azimuth,
                    "isPrimary": not entries,
                }
            )
    path = png_dir / "wallpapper.json"
    path.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return path


def run_wallpapper(manifest: Path, output: Path) -> None:
    """Invoke wallpapper with the manifest's directory as the working directory."""
    result = subprocess.run(
        ["wallpapper", "-i", manifest.name, "-o", str(output)],
        cwd=manifest.parent,
        # Inspected below so the failure carries wallpapper's own diagnostics.
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit(
            f"wallpapper failed ({result.returncode}):\n{result.stdout}{result.stderr}"
        )
    print(result.stdout.strip())


def sips_info(path: Path) -> dict[str, str]:
    """Read the ImageIO properties macOS itself will use."""
    result = subprocess.run(
        [
            "sips",
            "-g",
            "pixelWidth",
            "-g",
            "pixelHeight",
            "-g",
            "profile",
            "-g",
            "bitsPerSample",
            "-g",
            "space",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = {}
    for line in result.stdout.splitlines():
        name, _, value = line.strip().partition(": ")
        if name and value:
            info[name] = value
    return info


def heif_summary(path: Path) -> dict[str, Any]:
    """Parse heif-info into item count and per-item dimensions."""
    result = subprocess.run(
        ["heif-info", str(path)], capture_output=True, text=True, check=True
    )
    text = result.stdout
    items = [
        {"width": int(w), "height": int(h)}
        for w, h in re.findall(r"image: (\d+)x(\d+)", text)
    ]
    return {"items": items, "raw": text.strip()}


def decode_items(heic: Path, directory: Path) -> list[Path]:
    """Decode every image in the HEIC with macOS ImageIO.

    Returns an empty list when Swift is unavailable; the caller then skips the
    numeric comparison rather than reporting numbers from a decoder that ignores
    the colour profile.
    """
    helper = REPO_ROOT / "scripts" / "decode_heic_items.swift"
    if not helper.exists() or not shutil.which("swift"):
        return []
    result = subprocess.run(
        ["swift", str(helper), str(heic), str(directory)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"ImageIO decode failed:\n{result.stdout}{result.stderr}")
    return sorted(directory.glob("item-*.png"))


def read_solar_metadata(heic: Path) -> dict[str, Any]:
    """Parse the solar block wallpapper embeds, which is what macOS reads."""
    result = subprocess.run(
        ["wallpapper", "-e", str(heic)],
        check=False,
        capture_output=True,
        text=True,
    )
    text = f"{result.stdout}\n{result.stderr}"
    solar: list[dict[str, float]] = []
    appearance: dict[str, int] = {}
    in_solar = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_solar = stripped == "[SOLAR]"
            continue
        solar_match = re.search(
            r"image index:\s*(\d+),\s*azimuth:\s*(-?[\d.]+),\s*altitude:\s*(-?[\d.]+)",
            stripped,
        )
        if solar_match and in_solar:
            solar.append(
                {
                    "index": int(solar_match.group(1)),
                    "azimuth": float(solar_match.group(2)),
                    "altitude": float(solar_match.group(3)),
                }
            )
            continue
        appearance_match = re.search(r"image index:\s*(\d+),\s*(dark|light)", stripped)
        if appearance_match:
            appearance[appearance_match.group(2)] = int(appearance_match.group(1))
    return {"solar": solar, "appearance": appearance}


def compare_png(left: Path, right: Path) -> dict[str, float]:
    """Normalised RMSE and peak difference between two PNGs, ignoring profiles."""
    with tempfile.TemporaryDirectory() as scratch:
        scratch_path = Path(scratch)
        plain = []
        for index, source in enumerate((left, right)):
            stripped = scratch_path / f"{index}.png"
            subprocess.run(
                ["magick", str(source), "-strip", str(stripped)],
                check=True,
                capture_output=True,
            )
            plain.append(stripped)

        metrics = {}
        for key, flag in (("rmse", "RMSE"), ("peak", "PAE")):
            result = subprocess.run(
                ["magick", "compare", "-metric", flag, *map(str, plain), "null:"],
                # `compare` exits non-zero when the images differ, which is the
                # usual case here; the metric is on stderr either way.
                check=False,
                capture_output=True,
                text=True,
            )
            match = re.search(r"\(([\d.eE+-]+)\)", result.stdout + result.stderr)
            if not match:
                raise SystemExit(
                    f"could not read {flag}: {result.stdout}{result.stderr}"
                )
            metrics[key] = float(match.group(1))
    return metrics


def main(argv: Sequence[str]) -> int:
    """Build the wallpaper and verify the result."""
    args = parse_args(argv)
    run_dir = repo_path(args.run)
    grade = load_grade(run_dir)
    if args.png_dir:
        png_dir = repo_path(args.png_dir)
    else:
        # Prefer the most processed set that exists: dithered, then starred,
        # then the raw grade.
        candidates = (
            run_dir / "png-dithered",
            run_dir / "png-stars",
            run_dir / "png",
        )
        png_dir = next(
            (candidate for candidate in candidates if candidate.is_dir()),
            run_dir / "png",
        )
    if not png_dir.is_dir():
        raise SystemExit(f"no PNG directory at {png_dir}")

    frames = select_frames(grade["frames"], args.elevations)
    manifest = write_wallpapper_manifest(png_dir, frames)

    output = repo_path(args.output) if args.output else run_dir / f"{run_dir.name}.heic"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)

    print(f"packaging {len(frames)} frames -> {output}")
    run_wallpapper(manifest, output)

    size_mb = output.stat().st_size / 1e6
    info = sips_info(output)
    summary = heif_summary(output)

    print(f"\nfile:        {output}")
    print(f"bytes:       {output.stat().st_size:,} ({size_mb:.2f} MB)")
    print(f"dimensions:  {info.get('pixelWidth')}x{info.get('pixelHeight')}")
    print(f"profile:     {info.get('profile', 'none')}")
    print(f"bit depth:   {info.get('bitsPerSample', 'unknown')} per sample")
    shapes = sorted({f"{item['width']}x{item['height']}" for item in summary["items"]})
    print(f"items:       {len(summary['items'])} ({', '.join(shapes)})")

    expected = grade["output"]
    problems = []
    if (info.get("pixelWidth"), info.get("pixelHeight")) != (
        str(expected["width"]),
        str(expected["height"]),
    ):
        problems.append(
            f"expected {expected['width']}x{expected['height']}, "
            f"got {info.get('pixelWidth')}x{info.get('pixelHeight')}"
        )
    if info.get("profile") != "Display P3":
        problems.append(
            f"colour profile is {info.get('profile')!r}, expected Display P3"
        )
    if len(summary["items"]) != len(frames):
        problems.append(
            f"{len(summary['items'])} items embedded for {len(frames)} frames"
        )

    metadata = read_solar_metadata(output)
    nodes = metadata["solar"]
    altitudes = sorted({round(entry["altitude"], 2) for entry in nodes})
    azimuths = sorted({entry["azimuth"] for entry in nodes})
    print(
        f"solar meta:  {len(nodes)} nodes "
        f"({len(azimuths)} azimuths x {len(altitudes)} altitudes), "
        f"altitudes {altitudes}"
    )
    if metadata["appearance"]:
        print(f"appearance:  {metadata['appearance']}")
    expected_altitudes = sorted(round(frame["elevation_deg"], 2) for frame in frames)
    if altitudes != expected_altitudes:
        problems.append(f"embedded altitudes {altitudes} != {expected_altitudes}")
    if len(nodes) != len(frames) * len(solar_azimuths()):
        problems.append(
            f"{len(nodes)} solar nodes for {len(frames)} frames x "
            f"{len(solar_azimuths())} azimuths"
        )
    indices_per_altitude = {}
    for entry in nodes:
        indices_per_altitude.setdefault(round(entry["altitude"], 2), set()).add(
            entry["index"]
        )
    ambiguous = {
        altitude: indices
        for altitude, indices in indices_per_altitude.items()
        if len(indices) > 1
    }
    if ambiguous:
        problems.append(f"altitudes mapped to several items: {ambiguous}")

    if not args.no_verify:
        with tempfile.TemporaryDirectory() as scratch:
            decoded = decode_items(output, Path(scratch))
            if not decoded:
                print("\nround-trip:  skipped (swift/ImageIO unavailable)")
            else:
                # wallpapper does not keep manifest order: the solar block maps
                # each HEIC item index to an altitude, so pair through that.
                index_by_altitude = {
                    round(entry["altitude"], 2): entry["index"]
                    for entry in metadata["solar"]
                }
                print(
                    "\nround-trip comparison (ImageIO-decoded HEIC item vs graded PNG):"
                )
                for frame in frames:
                    altitude = round(frame["elevation_deg"], 2)
                    index = index_by_altitude.get(altitude)
                    if index is None:
                        problems.append(f"no HEIC item claims altitude {altitude}")
                        continue
                    item = Path(scratch) / f"item-{index + 1}.png"
                    if not item.exists():
                        problems.append(f"HEIC item {index} did not decode")
                        continue
                    source = png_dir / Path(frame["file"]).name
                    metrics = compare_png(source, item)
                    print(
                        f"  {frame['elevation_deg']:+6.1f} deg  item {index}  "
                        f"RMSE {metrics['rmse'] * 100:.3f}%  "
                        f"peak {metrics['peak'] * 100:.2f}%"
                    )
                    if metrics["rmse"] > MAX_ROUNDTRIP_RMSE:
                        problems.append(
                            f"item {index} differs from its source by "
                            f"{metrics['rmse'] * 100:.2f}% RMSE"
                        )

    if problems:
        print("\nFAILED checks:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    print("\nall HEIC checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
