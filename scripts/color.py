"""Colourimetry constants shared by the render and grade stages."""

from __future__ import annotations

import numpy as np

# Rec.709 luma weights; the masters are scene-linear so this is a plain
# luminance measure rather than a perceptual one.
LUMA_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
