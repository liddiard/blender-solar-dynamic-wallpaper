"""Read the handful of PNG container facts the handoff depends on.

Kept separate from the Blender scripts so both the grading and the dithering
steps can share it without importing `bpy`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_header(path: Path) -> dict[str, Any]:
    """Read IHDR fields and the presence of colour profile chunks.

    Blender's `image.depth` reports its internal float buffer rather than the
    file encoding, so the container itself is the honest source for bit depth.
    """
    data = Path(path).read_bytes()
    if data[:8] != PNG_SIGNATURE:
        raise ValueError(f"{path} is not a PNG")
    length = int.from_bytes(data[8:12], "big")
    if data[12:16] != b"IHDR" or length != 13:
        raise ValueError(f"{path} has no IHDR chunk")

    chunks: set[str] = set()
    offset = 8
    while offset < len(data):
        size = int.from_bytes(data[offset : offset + 4], "big")
        name = data[offset + 4 : offset + 8].decode("latin1")
        chunks.add(name)
        offset += 12 + size
        if name == "IEND":
            break

    return {
        "width": int.from_bytes(data[16:20], "big"),
        "height": int.from_bytes(data[20:24], "big"),
        "bit_depth": data[24],
        "color_type": data[25],
        "has_iccp": "iCCP" in chunks,
        "has_cicp": "cICP" in chunks,
    }
