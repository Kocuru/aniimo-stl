"""Prepare gallery shots for Pixal3D multi-view: same scale in every view, square, black background.

Pixal3D's multi-view rig expects front/left/back/right orbit views 90 degrees apart, framed so the
object spans about 1/1.1 of the frame at its widest, at the same scale in every view. The gallery crops
and scales each view on its own, so the views are re-scaled here to a common object height (the height
of an object does not change when the camera orbits around it at eye level) and placed on one canvas size.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

RIG_VIEWS = ("front", "left", "back", "right")
PAD = 1.1
SIZE = 1024


def _crop_to_alpha(img: Image.Image, threshold: int = 12) -> Image.Image:
    a = np.asarray(img.getchannel("A"))
    ys, xs = np.nonzero(a > threshold)
    if not len(xs):
        raise ValueError("Ujęcie jest puste (całe przezroczyste).")
    return img.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))


def prepare(shots: dict[str, Path], out_dir: Path, swap_sides: bool = False, size: int = SIZE) -> dict[str, Path]:
    """shots: gallery view name -> RGBA PNG. Returns rig view name -> prepared RGB PNG (black background)."""
    mapping = {"front": "front", "back": "back", "left": "right" if swap_sides else "left",
               "right": "left" if swap_sides else "right"}
    crops = {}
    for rig, src_name in mapping.items():
        if src_name in shots:
            crops[rig] = _crop_to_alpha(Image.open(shots[src_name]).convert("RGBA"))
    if not crops:
        raise ValueError("Brak ujęć przód/lewo/tył/prawo.")
    height = max(c.height for c in crops.values())
    scaled = {k: c.resize((max(1, round(c.width * height / c.height)), height), Image.LANCZOS) for k, c in crops.items()}
    widest = max(max(c.width, c.height) for c in scaled.values())
    factor = size / PAD / widest
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    for rig in RIG_VIEWS:
        if rig not in scaled:
            continue
        c = scaled[rig]
        w, h = max(1, round(c.width * factor)), max(1, round(c.height * factor))
        c = c.resize((w, h), Image.LANCZOS)
        canvas = Image.new("RGB", (size, size), (0, 0, 0))
        canvas.paste(c, ((size - w) // 2, (size - h) // 2), c)
        path = out_dir / f"rig-{rig}.png"
        canvas.save(path)
        result[rig] = path
    return result
