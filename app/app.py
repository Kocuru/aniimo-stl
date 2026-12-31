"""Aniimo STL: pick an Aniimo, download its ready-made renders, send one to TRELLIS for a mesh,
turn the mesh into a printable STL. Gradio GUI, runs locally next to the 'Trellis2 + UltraTex' Pinokio app.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import gradio as gr

from aniimo_stl import gallery, mesh, trellis

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("ANIIMO_STL_DATA", ROOT / "data"))
SHOTS, MESHES, STL = DATA / "shots", DATA / "meshes", DATA / "stl"
SETTINGS = DATA / "settings.json"
CACHE = DATA / "cache" / "gallery-data.json"
LOOK_LABELS = {"normal": "Common", "umbral": "Umbral", **{f"sparkling-{i}": f"Sparkling {i}" for i in range(1, 13)}}

_species: list[gallery.Species] = []


# --- helpers -------------------------------------------------------------------------------------

def settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**kw) -> None:
    s = settings() | kw
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2), encoding="utf-8")


def species_list(refresh: bool = False) -> list[gallery.Species]:
    global _species
    if refresh or not _species:
        _species = gallery.load_species(CACHE, max_age_h=0 if refresh else 24)
    return _species


def find(slug: str | None) -> gallery.Species | None:
    return next((s for s in species_list() if s.slug == slug), None)


def find_form(sp: gallery.Species | None, slug: str | None) -> gallery.Form | None:
    return next((f for f in sp.forms if f.slug == slug), None) if sp else None


def safe_name(*parts: str) -> str:
    return re.sub(r"[^\w\-]+", "_", "-".join(p for p in parts if p)).strip("_")[:80] or "mesh"


def open_folder(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - local folder of this app
    return f"Otwarto: `{path}`"


# --- step 1: gallery shots -----------------------------------------------------------------------

def species_choices():
    return [(s.label, s.slug) for s in species_list()]


def on_species(slug):
    sp = find(slug)
    forms = [(f.name, f.slug) for f in sp.forms] if sp else []
    first = forms[0][1] if forms else None
    return gr.update(choices=forms, value=first), *on_form(slug, first)


def on_form(slug, form_slug):
    form = find_form(find(slug), form_slug)
    looks = [(LOOK_LABELS.get(l, l), l) for l in form.looks] if form else []
    return (gr.update(choices=looks, value="normal" if form and "normal" in form.looks else (looks[0][1] if looks else None)),)


def refresh_species():
    species_list(refresh=True)
    return gr.update(choices=species_choices()), f"Lista odświeżona: {len(_species)} Aniimo."


def download(slug, form_slug, look, spin, progress=gr.Progress()):
    sp = find(slug)
    form = find_form(sp, form_slug)
    if not sp or not form or not look:
        raise gr.Error("Wybierz Aniimo, formę i wygląd.")
    res = gallery.download_shots(sp, form, look, SHOTS, spin=spin, progress=progress)
    items = [(str(p), gallery.VIEW_LABELS[v]) for v, p in res["shots"].items()]
    msg = f"{sp.name} · {form.name} · {LOOK_LABELS.get(look, look)}: nowych {res['saved']}, było {res['skipped']}"
    if res["missing"]:
        msg += f", brak {res['missing']}"
    state = {k: str(v) for k, v in res["shots"].items()} | {"_name": safe_name(sp.slug, form.slug, look)}
    return items, msg, state, gr.update(value="threequarter" if "threequarter" in res["shots"] else None)


# --- step 2: TRELLIS -------------------------------------------------------------------------------

def check_trellis(url):
    found = trellis.find_url(url or None)
    if not found:
        return url, ("Nie widzę TRELLIS-a. Uruchom w Pinokio „Trellis2 + UltraTex” (Start) i sprawdź adres "
                     "z przycisku „Open Trellis2 + UltraTex”.")
    save_settings(trellis_url=found)
    return found, f"Połączono z TRELLIS: `{found}`"


def generate(shots, view, url, vram, faces, seed, progress=gr.Progress()):
    if not shots or view not in shots:
        raise gr.Error("Najpierw pobierz ujęcia w kroku 1 i wybierz jedno z nich.")
    found = trellis.find_url(url or None)
    if not found:
        raise gr.Error("TRELLIS nie odpowiada. Uruchom go w Pinokio i kliknij „Sprawdź połączenie”.")
    progress(0.1, desc="TRELLIS generuje siatkę (pierwszy raz pobiera modele, to potrwa)…")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = MESHES / f"{shots['_name']}-{view}-{stamp}.glb"
    path, status = trellis.generate_mesh(found, Path(shots[view]), out, vram=vram, faces=int(faces), seed=int(seed))
    return str(path), str(path), f"Siatka gotowa: `{path.name}`  \n{status}", str(path)


def use_uploaded(file):
    if not file:
        return gr.update(), gr.update(), "", None
    src = Path(file)
    if src.suffix.lower() not in mesh.SUFFIXES:
        raise gr.Error("Obsługiwane pliki: GLB, GLTF, OBJ, PLY, STL.")
    dst = MESHES / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    return str(dst), str(dst), f"Wczytano własną siatkę: `{dst.name}`", str(dst)


# --- step 3: STL -----------------------------------------------------------------------------------

def make_stl(mesh_path, height, resolution_label, largest_only, smooth, progress=gr.Progress()):
    if not mesh_path or not Path(mesh_path).exists():
        raise gr.Error("Najpierw wygeneruj albo wczytaj siatkę w kroku 2.")
    progress(0.2, desc="Domykam i wygładzam siatkę…")
    src = Path(mesh_path)
    res = mesh.to_stl(src, STL / f"{src.stem}-{int(height)}mm.stl", height_mm=float(height),
                      resolution=mesh.RESOLUTIONS.get(resolution_label, 256), smooth=int(smooth),
                      y_up=src.suffix.lower() != ".stl", largest_only=largest_only)
    return str(res.path), str(res.path), res.summary()


# --- UI --------------------------------------------------------------------------------------------

def build() -> gr.Blocks:
    try:
        choices = species_choices()
        startup = f"{len(choices)} Aniimo w galerii."
    except OSError as e:
        choices, startup = [], f"Nie udało się pobrać listy Aniimo ({e}). Sprawdź internet i kliknij „Odśwież listę”."
    with gr.Blocks(title="Aniimo STL") as demo:
        gr.Markdown("# Aniimo STL\nUjęcia z [galerii aniimotools.dev](https://aniimotools.dev/gallery/) → siatka z TRELLIS → STL do druku. "
                    "Modele należą do twórców gry Aniimo: tylko na własny użytek.")
        shots_state = gr.State({})
        mesh_state = gr.State(None)

        with gr.Accordion("Połączenie z TRELLIS", open=False):
            with gr.Row():
                url = gr.Textbox(settings().get("trellis_url", trellis.DEFAULT_URL), label="Adres TRELLIS (Gradio)", scale=4)
                check = gr.Button("Sprawdź połączenie", scale=1)
            conn = gr.Markdown()

        gr.Markdown("## 1 · Ujęcia z galerii")
        with gr.Row():
            sp = gr.Dropdown(choices, label="Aniimo", filterable=True, scale=3)
            form = gr.Dropdown([], label="Forma", scale=2)
            look = gr.Dropdown([], label="Wygląd", scale=2)
            spin = gr.Checkbox(label="+ obrót 360° (24 klatki)", scale=1)
        with gr.Row():
            dl_btn = gr.Button("Pobierz ujęcia", variant="primary")
            refresh = gr.Button("Odśwież listę Aniimo", size="sm")
            shots_folder = gr.Button("Otwórz folder ujęć", size="sm")
        dl_msg = gr.Markdown(startup)
        shots_view = gr.Gallery(label="Ujęcia", columns=5, height=260, object_fit="contain")

        gr.Markdown("## 2 · Siatka z TRELLIS")
        with gr.Row():
            view = gr.Radio([(gallery.VIEW_LABELS[v], v) for v in gallery.VIEWS], value="threequarter",
                            label="Ujęcie wysyłane do TRELLIS (najlepiej trzy czwarte albo przód)")
        with gr.Row():
            vram = gr.Radio([("Low VRAM (8–12 GB)", "low"), ("High VRAM (16 GB+)", "high")], value="low", label="Tryb")
            faces = gr.Slider(50_000, 700_000, value=250_000, step=10_000, label="Liczba ścian")
            seed = gr.Number(-1, label="Seed (-1 = losowy)", precision=0)
        with gr.Row():
            gen_btn = gr.Button("Generuj siatkę w TRELLIS", variant="primary")
            upload = gr.File(label="…albo wczytaj własną siatkę (GLB/OBJ/PLY/STL)", file_types=list(mesh.SUFFIXES), height=90)
        gen_msg = gr.Markdown()
        with gr.Row():
            mesh_view = gr.Model3D(label="Siatka", height=380)
            mesh_file = gr.File(label="Plik siatki")

        gr.Markdown("## 3 · STL do druku")
        with gr.Row():
            height = gr.Number(80, label="Wysokość [mm]", minimum=10, maximum=500, precision=0)
            res = gr.Dropdown(list(mesh.RESOLUTIONS), value="Standard (256)", label="Szczegółowość")
            smooth = gr.Slider(0, 30, value=10, step=1, label="Wygładzanie")
            largest = gr.Checkbox(True, label="Tylko największa bryła (usuwa luźne okruchy)")
        with gr.Row():
            stl_btn = gr.Button("Zrób STL", variant="primary")
            stl_folder = gr.Button("Otwórz folder STL", size="sm")
        stl_msg = gr.Markdown()
        with gr.Row():
            stl_view = gr.Model3D(label="STL", height=380)
            stl_file = gr.File(label="Pobierz STL")

        check.click(check_trellis, url, [url, conn])
        sp.change(on_species, sp, [form, look])
        form.change(on_form, [sp, form], [look])
        refresh.click(refresh_species, None, [sp, dl_msg])
        dl_btn.click(download, [sp, form, look, spin], [shots_view, dl_msg, shots_state, view])
        shots_folder.click(lambda: open_folder(SHOTS), None, dl_msg)
        gen_btn.click(generate, [shots_state, view, url, vram, faces, seed], [mesh_view, mesh_file, gen_msg, mesh_state])
        upload.upload(use_uploaded, upload, [mesh_view, mesh_file, gen_msg, mesh_state])
        stl_btn.click(make_stl, [mesh_state, height, res, largest, smooth], [stl_view, stl_file, stl_msg])
        stl_folder.click(lambda: open_folder(STL), None, stl_msg)
    return demo


if __name__ == "__main__":
    for d in (SHOTS, MESHES, STL):
        d.mkdir(parents=True, exist_ok=True)
    port = int(os.environ.get("ANIIMO_STL_PORT", "7890"))
    build().queue().launch(server_name="127.0.0.1", server_port=port, allowed_paths=[str(DATA)], inbrowser=False)
