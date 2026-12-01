"""Opt-in end-to-end integration test.

Runs the full pipeline at a tiny resolution. It is skipped unless
`SOLAR_INTEGRATION=1` is set, because it needs Blender, ImageMagick,
wallpapper, Swift and the macOS Display P3 profile.

    SOLAR_INTEGRATION=1 uv run python -m unittest tests.test_integration -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import minimal_config

REPO_ROOT = Path(__file__).resolve().parents[1]
P3_PROFILE = Path("/System/Library/ColorSync/Profiles/Display P3.icc")


def integration_enabled() -> bool:
    return os.environ.get("SOLAR_INTEGRATION") == "1"


@unittest.skipUnless(
    integration_enabled(),
    "set SOLAR_INTEGRATION=1 to run the end-to-end pipeline",
)
class PipelineIntegrationTest(unittest.TestCase):
    def test_small_end_to_end_run(self) -> None:
        missing = [
            tool
            for tool in ("blender", "magick", "wallpapper", "swift", "sips")
            if shutil.which(tool) is None
        ]
        if missing:
            self.skipTest(f"missing tools: {', '.join(missing)}")
        if not P3_PROFILE.exists():
            self.skipTest(f"missing colour profile: {P3_PROFILE}")

        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            config = minimal_config()
            config["run"] = {"tag": "integration", "out_dir": str(root / "out")}
            config["wallpaper"] = {"width": 128, "height": 128}
            config["preview"]["max_size"] = 32
            config["sun_positions"] = [
                {"elevation_deg": -24, "exposure_ev": 5.2},
                {"elevation_deg": 0, "exposure_ev": -3.44},
            ]
            config["stars"] = {
                "enabled": True,
                "count": 32,
                "seed": 3,
                "fade": {"start_elevation_deg": 0, "full_elevation_deg": -20},
            }
            config["delivery"] = {
                "dither": {"amplitude_lsb8": 0.8, "grain": 2, "seed": 0}
            }
            config_path = root / "sky.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            run_dir = root / "out" / "integration"

            self.run_command(
                [
                    "blender",
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "-P",
                    str(REPO_ROOT / "scripts/render_sky.py"),
                    "--",
                    "--config",
                    str(config_path),
                ]
            )
            self.run_command(
                [
                    "blender",
                    "-b",
                    "--factory-startup",
                    "--python-exit-code",
                    "1",
                    "-P",
                    str(REPO_ROOT / "scripts/grade_sky.py"),
                    "--",
                    "--run",
                    str(run_dir),
                ]
            )
            self.run_command(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/add_stars.py"),
                    "--run",
                    str(run_dir),
                ]
            )
            self.run_command(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/dither_pngs.py"),
                    "--run",
                    str(run_dir),
                ]
            )
            self.run_command(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/build_wallpaper.py"),
                    "--run",
                    str(run_dir),
                    # The lossy round-trip RMSE threshold is calibrated for
                    # full-size wallpapers; at 128 px the dither noise dominates
                    # the comparison. Dimensions, profile and metadata are still
                    # verified, and check_banding.py decodes the HEIC below.
                    "--no-verify",
                    # This machine's HEVC encoder has no 4:4:4 profile; 0.99
                    # selects the widely supported 4:2:0 profile.
                    "--quality",
                    "0.99",
                ]
            )
            heic = run_dir / "integration.heic"
            self.run_command(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts/check_banding.py"),
                    "--run",
                    str(run_dir),
                    "--heic",
                    str(heic),
                    "--min-changing",
                    "0",
                ]
            )

            manifest = json.loads((run_dir / "manifest.json").read_text())
            self.assertEqual(len(manifest["frames"]), 2)
            for relative in (
                "exr/sky_e-24.000.exr",
                "exr/sky_e+00.000.exr",
                "png/sky_e-24.000.png",
                "png-stars/sky_e-24.000.png",
                "png-dithered/sky_e-24.000.png",
                "grade.json",
                "stars.json",
                "dither.json",
            ):
                self.assertTrue((run_dir / relative).exists(), relative)
            self.assertTrue(heic.exists())

    def run_command(self, command: list[str]) -> None:
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            self.fail(
                f"command failed ({result.returncode}): {' '.join(command)}\n"
                f"{result.stdout}\n{result.stderr}"
            )


if __name__ == "__main__":
    unittest.main()
