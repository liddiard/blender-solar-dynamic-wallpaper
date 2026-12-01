"""Thin wrapper around the `wallpapper` CLI and the metadata it embeds.

`build_wallpaper.py` encodes a HEIC from a manifest and verifies the result;
`check_banding.py` maps each HEIC item back to its solar altitude. Both need the
same parse of wallpapper's `-e` output, so it lives here rather than in either
stage.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import TypedDict

SOLAR_NODE = re.compile(
    r"image index:\s*(\d+),\s*azimuth:\s*(-?[\d.]+),\s*altitude:\s*(-?[\d.]+)"
)
APPEARANCE_ENTRY = re.compile(r"image index:\s*(\d+),\s*(dark|light)")


class SolarNode(TypedDict):
    """One (altitude, azimuth) node macOS matches the real sun against."""

    index: int
    azimuth: float
    altitude: float


class Metadata(TypedDict):
    """The solar and appearance blocks wallpapper embedded in a HEIC."""

    solar: list[SolarNode]
    appearance: dict[str, int]


def encode(manifest: Path, output: Path, quality: float = 1.0) -> str:
    """Encode `manifest` into `output`, returning wallpapper's stdout.

    `quality` is wallpapper's `-q` value in (0, 1]. The default 1.0 keeps the
    original command line; lower values use the more widely supported 4:2:0
    profile instead of 4:4:4 on machines that cannot encode the latter.
    """
    command = ["wallpapper", "-i", manifest.name, "-o", str(output)]
    if quality != 1.0:
        command += ["-q", str(quality)]
    result = subprocess.run(
        command,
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
    return result.stdout


def parse_metadata(text: str) -> Metadata:
    """Parse the solar and appearance blocks from wallpapper's `-e` output."""
    solar: list[SolarNode] = []
    appearance: dict[str, int] = {}
    in_solar = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_solar = stripped == "[SOLAR]"
            continue
        solar_match = SOLAR_NODE.search(stripped)
        if solar_match and in_solar:
            solar.append(
                {
                    "index": int(solar_match.group(1)),
                    "azimuth": float(solar_match.group(2)),
                    "altitude": float(solar_match.group(3)),
                }
            )
            continue
        appearance_match = APPEARANCE_ENTRY.search(stripped)
        if appearance_match:
            appearance[appearance_match.group(2)] = int(appearance_match.group(1))
    return {"solar": solar, "appearance": appearance}


def read_metadata(heic: Path) -> Metadata:
    """Parse the solar and appearance blocks wallpapper wrote into `heic`."""
    result = subprocess.run(
        ["wallpapper", "-e", str(heic)],
        check=False,
        capture_output=True,
        text=True,
    )
    return parse_metadata(f"{result.stdout}\n{result.stderr}")
