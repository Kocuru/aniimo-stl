import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from aniimo_stl import comfy, views  # noqa: E402


def _shot(path, w, h, obj_w, obj_h):
    """Transparent canvas w x h with an opaque white box obj_w x obj_h in the middle."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    box = Image.new("RGBA", (obj_w, obj_h), (255, 255, 255, 255))
    img.paste(box, ((w - obj_w) // 2, (h - obj_h) // 2))
    img.save(path)
    return path


def _bbox(path):
    a = np.asarray(Image.open(path).convert("L")) > 20
    ys, xs = np.nonzero(a)
    return xs.max() - xs.min() + 1, ys.max() - ys.min() + 1


def test_prepare_same_height_square_black(tmp_path):
    # gallery-like shots: each cropped and scaled differently; front is narrow, the sides are wide
    shots = {"front": _shot(tmp_path / "front.png", 300, 500, 200, 400),
             "left": _shot(tmp_path / "left.png", 700, 300, 600, 200),
             "back": _shot(tmp_path / "back.png", 250, 420, 200, 400),
             "right": _shot(tmp_path / "right.png", 600, 320, 600, 200),
             "threequarter": _shot(tmp_path / "tq.png", 100, 100, 50, 50)}
    out = views.prepare(shots, tmp_path / "rig")
    assert list(out) == ["front", "left", "back", "right"]
    heights = {k: _bbox(p)[1] for k, p in out.items()}
    assert max(heights.values()) - min(heights.values()) <= 2  # same object height in every view
    widths = {k: _bbox(p)[0] for k, p in out.items()}
    assert max(widths.values()) == pytest.approx(1024 / 1.1, abs=3)  # widest view spans 1/1.1 of the frame
    for p in out.values():
        img = Image.open(p)
        assert img.size == (1024, 1024) and img.mode == "RGB" and img.getpixel((0, 0)) == (0, 0, 0)


def test_prepare_swap_sides(tmp_path):
    shots = {"left": _shot(tmp_path / "l.png", 100, 100, 80, 40), "right": _shot(tmp_path / "r.png", 100, 100, 40, 80)}
    normal = views.prepare(shots, tmp_path / "a")
    swapped = views.prepare(shots, tmp_path / "b", swap_sides=True)
    assert _bbox(normal["left"])[0] > _bbox(normal["left"])[1]
    assert _bbox(swapped["left"])[0] < _bbox(swapped["left"])[1]


def test_workflow_graph():
    wf = comfy.workflow({"front": "f.png", "left": "l.png", "back": "b.png", "right": "r.png"}, seed=7, resolution=1536)
    assert wf["cond"]["class_type"] == "Pixal3DMultiViewConditioning"
    assert [wf["cond"]["inputs"][v][0] for v in ("front", "left", "back", "right")] == \
        ["load_front", "load_left", "load_back", "load_right"]
    assert wf["upsample"]["inputs"]["target_resolution"] == 1536
    assert wf["ss_sample"]["inputs"]["seed"] == 21 and wf["sh_sample"]["inputs"]["seed"] == 7
    for node in wf.values():  # every link points at an existing node
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in wf


def test_workflow_fine_quality_doubles_steps():
    names = {"front": "f.png", "left": "l.png", "back": "b.png", "right": "r.png"}
    std = comfy.workflow(names, seed=7)
    fine = comfy.workflow(names, seed=7, quality="fine")
    for node in ("ss_sample", "sh_sample", "hr_sample"):
        assert fine[node]["inputs"]["steps"] == 2 * std[node]["inputs"]["steps"]
    assert (std["ss_sample"]["inputs"]["steps"], std["sh_sample"]["inputs"]["steps"]) == (12, 20)  # the template
