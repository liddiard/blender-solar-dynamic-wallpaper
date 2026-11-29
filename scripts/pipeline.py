"""Shared plumbing for the pipeline stages.

Every stage runs as a plain script (`uv run python scripts/<stage>.py`, or
`blender -b -P scripts/<stage>.py` for the Blender stages) rather than as an
installed package. `python scripts/<stage>.py` already puts this directory on
`sys.path`; Blender does not, so the two Blender stages insert it themselves
before importing the helpers below.

`SCRIPTS_DIR` is this directory and `REPO_ROOT` its parent, so stages that
need to resolve repository files do not have to recompute `__file__`.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent


def script_argv() -> list[str]:
    """Arguments after the `--` separator Blender uses."""
    return sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []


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
    """Read a JSON object from disk, failing with a CLI-style error if absent."""
    if not path.exists():
        raise SystemExit(
            f"no {path.name} at {path} (paths are resolved from the repository root)"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Write pretty JSON via a temporary file so a failure leaves no half file."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def parse_elevations(text: str) -> list[float]:
    """Parse a `+20,0,-18` style argument into floats."""
    return [float(part) for part in text.split(",") if part.strip()]


def select_frames(
    frames: Sequence[dict[str, Any]], elevations: str | None
) -> list[dict[str, Any]]:
    """Pick the frames at the requested elevations, sorted by elevation.

    `elevations` is the raw CLI value; None or empty selects every frame.
    Raises ValueError when the run has no frame at a requested elevation, so
    each stage can translate that into its own error convention.
    """
    if not elevations:
        return sorted(frames, key=lambda frame: frame["elevation_deg"])
    by_elevation = {frame["elevation_deg"]: frame for frame in frames}
    wanted = parse_elevations(elevations)
    missing = [value for value in wanted if value not in by_elevation]
    if missing:
        raise ValueError(f"no frame at elevation(s): {sorted(missing)}")
    return sorted(
        (by_elevation[value] for value in wanted),
        key=lambda frame: frame["elevation_deg"],
    )
