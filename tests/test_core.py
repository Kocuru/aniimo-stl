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


def test_remove_detail_strips_fur_keeps_body(tmp_path):
    rng = np.random.default_rng(1)
    body = trimesh.creation.icosphere(subdivisions=3, radius=0.5)
    horn = trimesh.creation.cone(radius=0.08, height=0.4).apply_translation([0, 0, 0.45])  # 0.16 wide: survives
    hairs = []
    for _ in range(150):  # 0.006 thick, 0.25 long strands sticking out of the surface
        d = rng.normal(size=3)
        d /= np.linalg.norm(d)
        h = trimesh.creation.cylinder(radius=0.003, height=0.25)
        h.apply_transform(trimesh.geometry.align_vectors([0, 0, 1], d))
        h.apply_translation(d * 0.6)
        hairs.append(h)
    src = tmp_path / "furry.glb"
    trimesh.Scene([body, horn, *hairs]).export(src)
    kw = dict(height_mm=80, resolution=160, y_up=False, smooth=5)
    furry = mesh.to_stl(src, tmp_path / "a.stl", remove_detail_mm=0, **kw)
    clean = mesh.to_stl(src, tmp_path / "b.stl", remove_detail_mm=1.0, **kw)
    assert clean.watertight and clean.volume_cm3 > 0
    # hairs make the bounding box much wider than the body; without them it shrinks to the body
    assert furry.size_mm[0] > clean.size_mm[0] * 1.15
    # the horn (about 5 mm wide at this scale) stays: the model is still taller than it is wide
    assert clean.size_mm[2] > clean.size_mm[0] * 1.1


def test_remove_detail_too_big(tmp_path):
    with pytest.raises(ValueError, match="za duże"):
        mesh.to_stl(_yup_glb(tmp_path / "m.glb"), tmp_path / "m.stl", height_mm=10, resolution=64, remove_detail_mm=9)


def test_preview_is_light_and_cached(tmp_path):
    big = trimesh.creation.icosphere(subdivisions=6, radius=1.0)  # 81920 faces
    src = tmp_path / "big.glb"
    big.export(src)
    out = mesh.preview(src, tmp_path / "p.glb", target_faces=5000)
    small = mesh.load_geometry(out)
    assert len(small.faces) <= 5500 and small.extents == pytest.approx(big.extents, rel=0.05)
    stamp = out.stat().st_mtime
    assert mesh.preview(src, tmp_path / "p.glb", target_faces=5000).stat().st_mtime == stamp  # cached


def test_progress_is_called_even_though_gradio_progress_is_falsy(tmp_path, monkeypatch):
    """gr.Progress defines __len__ (0), so `if progress:` silently skipped every update (a real bug)."""
    from io import BytesIO
    from PIL import Image
    buf = BytesIO()
    Image.new("RGBA", (4, 4)).save(buf, "WEBP")
    monkeypatch.setattr(gallery, "get", lambda url, timeout=60: buf.getvalue())

    class FalsyProgress(list):
        def __call__(self, value, desc=""):
            self.append(desc)
    progress = FalsyProgress()
    assert not progress
    (sp,) = gallery.parse_species(DATA)
    gallery.download_shots(sp, sp.forms[0], "normal", tmp_path, delay=0, progress=progress)
    assert len(progress) == 5


def test_glb_path(tmp_path):
    glb = tmp_path / "x.glb"
    glb.write_bytes(b"x")
    assert trellis._glb_path([{"path": str(glb)}, "status"]) == glb
    assert trellis._glb_path([str(glb), "s"]) == glb
    assert trellis._glb_path(["nothing"]) is None
