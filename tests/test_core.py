import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from aniimo_stl import gallery, mesh, trellis  # noqa: E402

DATA = {"species": [
    {"s": "inferlupa", "n": "Inferlupa", "no": 4, "f": [
        {"k": None, "c": "base", "n": "Basic Form", "d": "inferlupa__1005500~42d8fb80", "l": 3},
        {"k": "v1005503", "c": "prismana", "n": "Prismana Form", "d": "inferlupa__1005503~425da9d5", "l": 1, "nh": True},
        {"k": "x", "c": "art", "n": "No model"}]},
    {"s": "empty", "n": "Empty", "f": [{"c": "base", "n": "Basic Form"}]},
]}


def test_parse_species():
    (sp,) = gallery.parse_species(DATA)
    assert sp.label == "Inferlupa (#004)"
    assert [(f.slug, f.model, f.version, f.looks) for f in sp.forms] == [
        ("base", "inferlupa__1005500", "42d8fb80", ["normal", "umbral"]),
        ("prismana-form", "inferlupa__1005503", "425da9d5", ["normal"])]


def test_urls():
    (sp,) = gallery.parse_species(DATA)
    base, prism = sp.forms
    assert gallery.stage_url(base, "front", "normal") == \
        "https://3d.aniimotools.dev/stage/inferlupa__1005500/front/normal.webp?v=42d8fb80"
    assert gallery.stage_url(base, "back", "umbral", halo=True).endswith("/back/umbral-halo.webp?v=42d8fb80")
    assert "-halo" not in gallery.stage_url(prism, "back", "normal", halo=True)
    assert gallery.spin_url(base, 23) == "https://3d.aniimotools.dev/spin/inferlupa__1005500/s345/normal.webp"


def test_download_shots(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image
    buf = BytesIO()
    Image.new("RGBA", (4, 4)).save(buf, "WEBP")
    calls = []
    monkeypatch.setattr(gallery, "get", lambda url, timeout=60: calls.append(url) or buf.getvalue())
    (sp,) = gallery.parse_species(DATA)
    res = gallery.download_shots(sp, sp.forms[0], "normal", tmp_path, delay=0)
    assert set(res["shots"]) == set(gallery.VIEWS) and res["saved"] == 5
    assert (tmp_path / "inferlupa" / "base" / "normal" / "front.png").exists()
    again = gallery.download_shots(sp, sp.forms[0], "normal", tmp_path, delay=0)
    assert again["saved"] == 0 and again["skipped"] == 5 and len(calls) == 5
    with pytest.raises(ValueError):
        gallery.download_shots(sp, sp.forms[1], "umbral", tmp_path, delay=0)


def _yup_glb(path, holes=True, crumbs=False):
    body = trimesh.creation.capsule(height=1.0, radius=0.3)
    if holes:
        body.update_faces(np.arange(len(body.faces)) % 17 != 0)
    body.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))  # Z-up -> Y-up (glTF)
    parts = [body, trimesh.creation.icosphere(radius=0.25).apply_translation([0, 0.8, 0])]
    if crumbs:
        parts.append(trimesh.creation.icosphere(radius=0.05).apply_translation([2, 0, 0]))
    trimesh.Scene(parts).export(path)
    return path


def test_to_stl_watertight_and_scaled(tmp_path):
    res = mesh.to_stl(_yup_glb(tmp_path / "m.glb", crumbs=True), tmp_path / "m.stl", height_mm=60, resolution=96)
    out = trimesh.load(res.path)
    assert res.watertight and out.is_watertight and res.parts_dropped == 1
    assert res.size_mm[2] == pytest.approx(60, abs=0.2)
    assert out.bounds[0][2] == pytest.approx(0, abs=1e-6)
    assert res.size_mm[2] > res.size_mm[0]  # stands upright (Y-up converted to Z-up)
    assert "Szczelna" in res.summary()


def test_to_stl_validation(tmp_path):
    with pytest.raises(ValueError):
        mesh.to_stl(_yup_glb(tmp_path / "m.glb"), tmp_path / "m.stl", height_mm=0)


def test_glb_path(tmp_path):
    glb = tmp_path / "x.glb"
    glb.write_bytes(b"x")
    assert trellis._glb_path([{"path": str(glb)}, "status"]) == glb
    assert trellis._glb_path([str(glb), "s"]) == glb
    assert trellis._glb_path(["nothing"]) is None
