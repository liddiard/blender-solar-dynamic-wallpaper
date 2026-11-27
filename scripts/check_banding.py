#!/usr/bin/env python3
"""Measure banding in a finished wallpaper by decoding it the way macOS does.

Banding shows up as runs of identical values along the vertical gradient, so the
check samples several columns per frame, finds the longest such run, and reports
how often adjacent rows differ. A gradient that is dithered enough to survive
the HEIC encode keeps those runs short.

    uv run python scripts/check_banding.py --run out/delivery-2560x1664 \
        --heic out/delivery-2560x1664/solar-2560x1664-d08.heic

Exit status is 0 when every frame stays under the plateau threshold.
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DECODER = REPO_ROOT / "scripts" / "decode_heic_items.swift"

# A smooth 8-bit gradient without dither changes value once every ~20 rows, so
# only ~5% of adjacent rows differ. Dither breaks those hard edges into noisy
# transitions and pushes this well above the threshold below.
DEFAULT_MIN_CHANGING = 0.15


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse banding-check flags."""
    parser = argparse.ArgumentParser(
        prog="check_banding.py",
        description="Report vertical banding statistics for a HEIC wallpaper.",
    )
    parser.add_argument("--run", required=True, help="run directory with grade.json")
    parser.add_argument("--heic", required=True, help="wallpaper to inspect")
    parser.add_argument(
        "--min-changing",
        type=float,
        default=DEFAULT_MIN_CHANGING,
        help=f"minimum fraction of rows that must differ from their neighbour "
        f"(default {DEFAULT_MIN_CHANGING})",
    )
    parser.add_argument(
        "--columns",
        type=int,
        default=3,
        help="how many vertical sample columns per frame (default 3)",
    )
    return parser.parse_args(argv)


def repo_path(value: str | Path) -> Path:
    """Resolve a path relative to the repository root."""
    path = Path(value)
    if path.is_absolute():
        return path
    return REPO_ROOT / path


def decode_items(heic: Path, directory: Path) -> int:
    """Decode every HEIC item to PNG with ImageIO; return the item count."""
    result = subprocess.run(
        ["swift", str(DECODER), str(heic), str(directory)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"ImageIO decode failed:\n{result.stdout}{result.stderr}")
    return int(result.stdout.strip() or 0)


def read_column(path: Path, x: int, height: int) -> list[int]:
    """Read one vertical column as 16-bit luminance codes."""
    result = subprocess.run(
        [
            "magick",
            str(path),
            "-crop",
            f"1x{height}+{x}+0",
            "+repage",
            "-colorspace",
            "Gray",
            "-depth",
            "16",
            "-endian",
            "MSB",
            "gray:-",
        ],
        capture_output=True,
        check=True,
    )
    return [
        int.from_bytes(result.stdout[i : i + 2], "big")
        for i in range(0, len(result.stdout), 2)
    ]


def profile_stats(column: Sequence[int]) -> dict[str, float]:
    """Longest plateau and the fraction of rows that differ from their neighbour."""
    longest = 1
    current = 1
    changes = 0
    for previous, value in itertools.pairwise(column):
        if value == previous:
            current += 1
            longest = max(longest, current)
        else:
            current = 1
            changes += 1
    return {
        "plateau": longest,
        "changing": changes / max(1, len(column) - 1),
        "levels": len(set(column)),
    }


def main(argv: Sequence[str]) -> int:
    """Report per-frame banding statistics and a pass/fail verdict."""
    args = parse_args(argv)
    run_dir = repo_path(args.run)
    heic = repo_path(args.heic)
    grade = json.loads((run_dir / "grade.json").read_text(encoding="utf-8"))
    width = grade["output"]["width"]
    height = grade["output"]["height"]

    metadata = subprocess.run(
        ["wallpapper", "-e", str(heic)],
        check=False,
        capture_output=True,
        text=True,
    )
    index_by_altitude: dict[float, int] = {}
    for line in f"{metadata.stdout}\n{metadata.stderr}".splitlines():
        if "image index:" in line and "altitude:" in line:
            parts = line.replace(",", " ").split()
            index = int(parts[parts.index("index:") + 1])
            altitude = float(parts[parts.index("altitude:") + 1])
            index_by_altitude[round(altitude, 2)] = index

    with tempfile.TemporaryDirectory() as scratch:
        count = decode_items(heic, Path(scratch))
        if count < 1:
            raise SystemExit("no images decoded")
        sample_columns = [
            round(width * (0.25 + 0.25 * step)) for step in range(args.columns)
        ]

        print(
            f"{'elev':>7} {'plateau8':>8} {'changing8':>9} {'levels8':>7}  "
            f"columns {sample_columns}"
        )
        failures = 0
        for altitude, index in sorted(index_by_altitude.items()):
            item = Path(scratch) / f"item-{index + 1}.png"
            if not item.exists():
                print(f"{altitude:>+7.1f}  item {index} did not decode")
                failures += 1
                continue
            stats = [
                profile_stats(read_column(item, x, height)) for x in sample_columns
            ]
            plateau = max(entry["plateau"] for entry in stats)
            changing = sum(entry["changing"] for entry in stats) / len(stats)
            levels = min(entry["levels"] for entry in stats)
            verdict = "" if changing >= args.min_changing else "  <-- banding likely"
            if verdict:
                failures += 1
            print(
                f"{altitude:>+7.1f} {plateau:>8d} {changing * 100:>8.1f}% "
                f"{levels:>7d}{verdict}"
            )

    print(
        f"\nframes below the {args.min_changing * 100:.0f}% transition threshold: "
        f"{failures}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
