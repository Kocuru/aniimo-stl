import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANIIMO_STL_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("GRADIO_TEMP_DIR", str(tmp_path / "gradio"))
    import app as module
    module = importlib.reload(module)
    from aniimo_stl import gallery
    from tests.test_core import DATA
    module._species = gallery.parse_species(DATA)
    return module


def test_species_and_form_updates(app):
    form, look = app.on_species("inferlupa")
    assert form["value"] == "base" and look["value"] == "normal"  # one update per output, not a tuple
    assert [c[1] for c in look["choices"]] == ["normal", "umbral"]
    assert app.on_form("inferlupa", "prismana-form")["choices"] == [("Common", "normal")]


def test_dropped_path(app, tmp_path):
    shot = tmp_path / "gradio" / "abc" / "back.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    url = f"http://127.0.0.1:7890/gradio_api/file={shot}#123"
    assert app.dropped_path(url) == shot.resolve()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"x")
    assert app.dropped_path(f"http://127.0.0.1:7890/gradio_api/file={outside}") is None
    assert app.dropped_path("https://example.com/a.png") is None
    text = tmp_path / "gradio" / "abc" / "notes.txt"
    text.write_text("x")
    assert app.dropped_path(f"http://x/gradio_api/file={text}") is None


def test_shot_drop_selects_view(app, tmp_path):
    shot = tmp_path / "gradio" / "h" / "back.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    shots = {"back": str(tmp_path / "data" / "shots" / "back.png"), "_order": ["back"], "_name": "x"}
    view, image = app.on_shot_drop(shots, f"http://x/gradio_api/file={shot}")
    assert view["value"] == "back" and image == str(shot.resolve())


def test_saved_meshes_and_selection(app, tmp_path):
    import trimesh
    meshes = tmp_path / "data" / "meshes"
    meshes.mkdir(parents=True)
    trimesh.creation.box().export(meshes / "old.glb")
    (meshes / "notes.txt").write_text("x")
    import os, time
    os.utime(meshes / "old.glb", (time.time() - 100, time.time() - 100))
    trimesh.creation.icosphere().export(meshes / "new.glb")
    assert [v for _, v in app.saved_meshes()] == ["new.glb", "old.glb"]
    view, file, msg, state = app.use_saved("old.glb", progress=lambda *a, **k: None)
    assert state == str((meshes / "old.glb").resolve()) and Path(view).name == "old-preview.glb"
    import gradio as gr
    with pytest.raises(gr.Error):
        app.use_saved("../../secret.glb", progress=lambda *a, **k: None)


def test_truncated_glb_is_rejected_and_never_overwrites(app, tmp_path):
    import trimesh
    import gradio as gr
    meshes = tmp_path / "data" / "meshes"
    meshes.mkdir(parents=True)
    good = meshes / "model.glb"
    trimesh.creation.icosphere(subdivisions=4).export(good)
    original = good.read_bytes()
    upload_dir = tmp_path / "upload"
    upload_dir.mkdir()
    cut = upload_dir / "model.glb"
    cut.write_bytes(original[: len(original) // 2])
    with pytest.raises(gr.Error, match="niekompletny"):
        app.use_uploaded(str(cut))
    assert good.read_bytes() == original
    assert "USZKODZONY" not in app.saved_meshes()[0][0]
    (meshes / "broken.glb").write_bytes(original[:100])
    assert any("USZKODZONY" in label for label, _ in app.saved_meshes())
    other = upload_dir / "other" / "model.glb"
    other.parent.mkdir()
    trimesh.creation.box().export(other)
    _, _, msg, state, _ = app.use_uploaded(str(other))
    assert Path(state).name == "model-2.glb" and good.read_bytes() == original
    same = upload_dir / "same" / "model.glb"
    same.parent.mkdir()
    same.write_bytes(original)
    assert Path(app.use_uploaded(str(same))[3]).name == "model.glb"


def test_mesh_name(app, tmp_path):
    shots = {"front": str(tmp_path / "a" / "front.png"), "_name": "inferlupa-base-normal"}
    assert app.mesh_name(tmp_path / "cache" / "front.png", shots, "front") == "inferlupa-base-normal-front"
    assert app.mesh_name(tmp_path / "my photo!.jpg", shots, "front") == "my_photo"


def test_generate_multi_makes_variants_with_consecutive_seeds(app, tmp_path, monkeypatch):
    shots = {"_name": "x-base-normal", "_order": ["front", "left", "back", "right"]}
    for v in shots["_order"]:
        shots[v] = str(tmp_path / f"{v}.png")
    calls = []

    def fake_generate(url, views, out, seed, resolution, progress, quality, expected_s):
        calls.append((seed, quality))
        progress(0.5, desc="liczy")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"glb")
        return out

    monkeypatch.setattr(app.comfy, "find_url", lambda *a, **k: "http://comfy")
    monkeypatch.setattr(app.comfy, "check", lambda url: {"node": True, "missing": []})
    monkeypatch.setattr(app.comfy, "generate", fake_generate)
    monkeypatch.setattr(app.rig_views, "prepare", lambda views, folder, swap_sides: views)
    monkeypatch.setattr(app, "view_of", lambda path, z_up=False: str(path))
    seen = []
    result = app.generate_multi(shots, "", False, 1536, 100, "fine", 3, progress=lambda v, desc="": seen.append(v))
    assert calls == [(100, "fine"), (101, "fine"), (102, "fine")]
    assert len({p.name for p in app.MESHES.glob("*.glb")}) == 3  # distinct files, none overwritten
    assert "Gotowe warianty (3)" in result[2] and "seed 102" in result[2]
    assert max(seen) < 1 and seen == sorted(seen)  # progress goes across all variants
