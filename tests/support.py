"""Shared fixtures for the regression tests."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Any


def minimal_config() -> dict[str, Any]:
    """A valid config small enough for unit tests."""
    return {
        "run": {"tag": "test", "out_dir": "out"},
        "render": {
            "samples": 1,
            "seed": 0,
            "exr_codec": "ZIP",
            "color_depth": 32,
            "denoise": False,
        },
        "wallpaper": {"width": 64, "height": 64},
        "sky": {
            "sun_disc": False,
            "sun_size_deg": 0.545,
            "altitude_m": 0.0,
            "air_density": 1.8,
            "aerosol_density": 0.8,
            "ozone_density": 0.7,
            "ground_albedo": 0.3,
            "sun_azimuth_deg": 0.0,
        },
        "camera": {
            "heading_deg": 0.0,
            "vfov_deg": 28.0,
            "frame_bottom_elevation_deg": 0.5,
            "sensor_mm": 36.0,
        },
        "sun_positions": [
            {"elevation_deg": -24, "exposure_ev": 5.2},
            {"elevation_deg": 0, "exposure_ev": -3.44},
            {"elevation_deg": 20, "exposure_ev": -4.92},
        ],
        "preview": {
            "enabled": True,
            "max_size": 32,
            "display_device": "Display P3",
            "view_transform": "AgX",
            "look": "None",
            "gamma": 1.0,
            "fixed_ev": -5.4,
        },
    }


def _chunk(name: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + name
        + data
        + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
    )


def png_bytes(
    *,
    width: int = 16,
    height: int = 16,
    bit_depth: int = 16,
    color_type: int = 2,
    extra_chunks: tuple[tuple[bytes, bytes], ...] = (),
) -> bytes:
    """Build a minimal PNG with an IHDR, optional chunks and an IEND."""
    header = struct.pack(
        ">IIBBBBB",
        width,
        height,
        bit_depth,
        color_type,
        0,
        0,
        0,
    )
    chunks = [_chunk(b"IHDR", header)]
    chunks.extend(_chunk(name, data) for name, data in extra_chunks)
    chunks.append(_chunk(b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def write_png(
    path: Path,
    *,
    width: int = 16,
    height: int = 16,
    bit_depth: int = 16,
    color_type: int = 2,
    iccp: bool = True,
) -> Path:
    """Write a minimal PNG, optionally carrying an iCCP chunk."""
    extra = ((b"iCCP", b"Display P3\x00\x00\x00"),) if iccp else ()
    path.write_bytes(
        png_bytes(
            width=width,
            height=height,
            bit_depth=bit_depth,
            color_type=color_type,
            extra_chunks=extra,
        )
    )
    return path
