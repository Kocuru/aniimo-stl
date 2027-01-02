"""Aniimo STL: pick an Aniimo, download its ready-made renders, send one to TRELLIS for a mesh,
turn the mesh into a printable STL. Gradio GUI, runs locally next to the 'Trellis2 + UltraTex' Pinokio app.
"""
from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import gradio as gr

from aniimo_stl import comfy, gallery, mesh, monitor, trellis
from aniimo_stl import views as rig_views

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("ANIIMO_STL_DATA", ROOT / "data"))
SHOTS, MESHES, STL = DATA / "shots", DATA / "meshes", DATA / "stl"
SETTINGS = DATA / "settings.json"
CACHE = DATA / "cache" / "gallery-data.json"
LOOK_LABELS = {"normal": "Common", "umbral": "Umbral", **{f"sparkling-{i}": f"Sparkling {i}" for i in range(1, 13)}}
IMAGE_SUFFIXES = {".png", ".webp", ".jpg", ".jpeg"}

_species: list[gallery.Species] = []

# Dragging a thumbnail from the gallery gives the browser an image URL, not a file, and Gradio's
# drop zone only takes files (it clears the field). This catches such a drop on the step-2 image and
# passes the URL to a hidden textbox; the backend maps it back to the local file.
DROP_JS = """
<script>
document.addEventListener("drop", (ev) => {
  const zone = ev.target.closest && ev.target.closest("#src-img");
  if (!zone || (ev.dataTransfer.files && ev.dataTransfer.files.length)) return;
  let url = ev.dataTransfer.getData("text/uri-list") || ev.dataTransfer.getData("text/plain");
  if (!url) {
    const m = (ev.dataTransfer.getData("text/html") || "").match(/src="([^"]+)"/);
    url = m ? m[1].replace(/&amp;/g, "&") : "";
  }
  if (!url) return;
  ev.preventDefault();
  ev.stopImmediatePropagation();
  const box = document.querySelector("#drop-url textarea, #drop-url input");
  if (!box) return;
  box.value = url + "#" + Date.now();
  box.dispatchEvent(new Event("input", { bubbles: true }));
}, true);
document.addEventListener("dragover", (ev) => {
  if (ev.target.closest && ev.target.closest("#src-img")) ev.preventDefault();
}, true);
</script>
"""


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
    return gr.update(choices=forms, value=first), on_form(slug, first)


def on_form(slug, form_slug):
    form = find_form(find(slug), form_slug)
    looks = [(LOOK_LABELS.get(l, l), l) for l in form.looks] if form else []
    return gr.update(choices=looks, value="normal" if form and "normal" in form.looks else (looks[0][1] if looks else None))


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
    state = {k: str(v) for k, v in res["shots"].items()} | {"_name": safe_name(sp.slug, form.slug, look),
                                                           "_order": list(res["shots"])}
    first = "threequarter" if "threequarter" in res["shots"] else next(iter(res["shots"]), None)
    return items, msg, state, gr.update(value=first), (state.get(first) if first else None)


def on_view(shots, view):
    """Radio in step 2 -> put that shot into the TRELLIS image."""
    return shots.get(view) if shots and view in shots else gr.update()


def on_shot_click(shots, evt: gr.SelectData):
    """Click on a thumbnail in step 1 -> that shot goes to step 2."""
    order = (shots or {}).get("_order") or []
    view = order[evt.index] if 0 <= evt.index < len(order) else None
    if view and view in shots:
        return gr.update(value=view), shots[view]
    return gr.update(), gr.update()


def on_shot_drop(shots, url):
    """Thumbnail dropped on the step-2 image: map the Gradio file URL back to the local shot."""
    path = dropped_path(url)
    if path is None:
        gr.Warning("Ten obrazek nie pochodzi z kroku 1. Zapisz go na dysku i przeciągnij plik.")
        return gr.update(), gr.update()
    view = next((v for v in (shots or {}).get("_order") or [] if Path(shots[v]).name == path.name), None)
    return (gr.update(value=view) if view else gr.update()), str(path)


def dropped_path(url: str) -> Path | None:
    from tempfile import gettempdir
    from urllib.parse import unquote
    raw = unquote((url or "").split("#")[0])
    if "file=" not in raw:
        return None
    path = Path(raw.split("file=", 1)[1].split("?")[0])
    allowed = [DATA.resolve(), Path(os.environ.get("GRADIO_TEMP_DIR", Path(gettempdir()) / "gradio")).resolve()]
    try:
        resolved = path.resolve()
    except OSError:
        return None
    if resolved.suffix.lower() not in IMAGE_SUFFIXES or not resolved.is_file():
        return None
    return resolved if any(a == resolved or a in resolved.parents for a in allowed) else None


# --- step 2: TRELLIS -------------------------------------------------------------------------------

def check_trellis(url):
    found = trellis.find_url(url or None)
    if not found:
        return url, ("Nie widzę TRELLIS-a. Uruchom w Pinokio „Trellis2 + UltraTex” (Start) i sprawdź adres "
                     "z przycisku „Open Trellis2 + UltraTex”.")
    save_settings(trellis_url=found)
    return found, f"Połączono z TRELLIS: `{found}`"


def mesh_name(image: Path, shots: dict, view: str | None) -> str:
    """Shot from step 1 -> '<aniimo>-<form>-<look>-<view>', any other image -> its file name.

    Gradio copies the image to its cache but keeps the file name, so the name is compared, not the path.
    """
    if shots and view in shots and Path(shots[view]).name == image.name:
        return f"{shots['_name']}-{view}"
    return safe_name(image.stem)


def generate(image, shots, view, url, vram, faces, seed, progress=gr.Progress()):
    if not image or not Path(image).exists():
        raise gr.Error("Brak obrazu dla TRELLIS. Pobierz ujęcia w kroku 1 albo przeciągnij obraz do pola w kroku 2.")
    found = trellis.find_url(url or None)
    if not found:
        raise gr.Error("TRELLIS nie odpowiada. Uruchom go w Pinokio i kliknij „Sprawdź połączenie”.")
    progress(0.1, desc="TRELLIS generuje siatkę (pierwszy raz pobiera modele, to potrwa)…")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    src = Path(image)
    out = MESHES / f"{mesh_name(src, shots, view)}-{stamp}.glb"
    path, status = trellis.generate_mesh(found, src, out, vram=vram, faces=int(faces), seed=int(seed))
    return view_of(path), str(path), f"Siatka gotowa: `{path.name}`  \n{status}", str(path)


# --- step 2b: Pixal3D multi-view (4 shots) --------------------------------------------------------------

def _app_port() -> int:
    return int(os.environ.get("ANIIMO_STL_PORT", "7890"))


def check_pixal(url, progress=gr.Progress()):
    progress(None, desc="Szukam ComfyUI…")
    found = comfy.find_url(url or None, skip_ports={_app_port()})
    if not found:
        return url, ("Nie widzę ComfyUI. Uruchom w Pinokio „Trellis2 + UltraTex” i wklej tu adres z przycisku "
                     "„Open ComfyUI”."), gr.update(visible=False)
    save_settings(comfy_url=found)
    try:
        info = comfy.check(found)
    except Exception as e:  # noqa: BLE001
        return found, f"ComfyUI pod `{found}` nie odpowiada poprawnie: {e}", gr.update(visible=False)
    lines = [f"ComfyUI `{found}`, wersja {info['version']}, karta {info['vram_gb']} GB VRAM."]
    if not info["node"]:
        lines.append("**Ta wersja ComfyUI nie ma węzła Pixal3D Multi-View** (jest od 0.34.0). "
                     "Trzeba zaktualizować ComfyUI w aplikacji Trellis2 + UltraTex.")
        return found, "  \n".join(lines), gr.update(visible=False)
    if info["missing"]:
        size = sum(comfy.MODELS[f][2] for f in info["missing"])
        lines.append(f"Brakuje modeli ({size:.1f} GB): " + ", ".join(f"`{n}`" for n in info["missing"].values()) +
                     ". Kliknij „Pobierz modele Pixal3D”.")
        return found, "  \n".join(lines), gr.update(visible=True)
    lines.append("Pixal3D Multi-View gotowy.")
    return found, "  \n".join(lines), gr.update(visible=False)


def download_pixal(url, progress=gr.Progress()):
    found = comfy.find_url(url or None, skip_ports={_app_port()})
    if not found:
        raise gr.Error("Nie widzę ComfyUI.")
    info = comfy.check(found)
    comfy.download_models(found, list(info["missing"]), progress=progress)
    after = comfy.check(found)
    if after["missing"]:
        return ("Modele pobrane, ale ComfyUI ich jeszcze nie widzi. Zatrzymaj i uruchom ponownie "
                "Trellis2 + UltraTex w Pinokio, potem „Sprawdź Pixal3D”."), gr.update(visible=True)
    return "Modele Pixal3D pobrane i widoczne w ComfyUI.", gr.update(visible=False)


def preview_rig(shots, swap):
    if not shots or not shots.get("_order"):
        return []
    views = {v: Path(shots[v]) for v in shots.get("_order")}
    prepared = rig_views.prepare(views, DATA / "rig" / shots["_name"], swap_sides=swap)
    return [(str(p), gallery.VIEW_LABELS[name]) for name, p in prepared.items()]


def generate_multi(shots, url, swap, resolution, seed, quality="standard", variants=1, progress=gr.Progress()):
    if not shots or not shots.get("_order"):
        raise gr.Error("Najpierw pobierz ujęcia w kroku 1.")
    missing = [gallery.VIEW_LABELS[v] for v in rig_views.RIG_VIEWS if v not in shots]
    if missing:
        raise gr.Error("Brakuje ujęć: " + ", ".join(missing))
    found = comfy.find_url(url or None, skip_ports={_app_port()})
    if not found:
        raise gr.Error("ComfyUI nie odpowiada. Uruchom Trellis2 + UltraTex i kliknij „Sprawdź Pixal3D”.")
    info = comfy.check(found)
    if not info["node"] or info["missing"]:
        raise gr.Error("Pixal3D nie jest gotowy. Kliknij „Sprawdź Pixal3D”.")
    progress(0.05, desc="Przygotowuję 4 ujęcia…")
    views = {v: Path(shots[v]) for v in shots.get("_order")}
    prepared = rig_views.prepare(views, DATA / "rig" / shots["_name"], swap_sides=swap)
    n = max(1, min(8, int(variants or 1)))
    quality = quality if quality in comfy.QUALITY_STEPS else "standard"
    # a fixed seed gives repeatable variants: seed, seed + 1, ...; -1 gives random ones
    seeds = [int(seed) + i if int(seed) >= 0 else int.from_bytes(os.urandom(3), "big") for i in range(n)]
    key = f"pixal3d_seconds_{int(resolution)}" + ("" if quality == "standard" else f"_{quality}")
    default_s = (120 if int(resolution) <= 1024 else 240) * (1 if quality == "standard" else 2)
    done = []
    for i, s in enumerate(seeds):
        def part(value, desc="", i=i):
            progress(0.08 + 0.87 * (i + value) / n, desc=f"Wariant {i + 1} z {n}: {desc}" if n > 1 else desc)
        part(0, desc="Wysyłam ujęcia do ComfyUI…")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = MESHES / f"{shots['_name']}-4views-{stamp}-s{s}.glb"
        started = datetime.now()
        path = comfy.generate(found, prepared, out, seed=s, resolution=int(resolution), progress=part, quality=quality,
                              expected_s=float(settings().get(key, default_s)))
        took = (datetime.now() - started).total_seconds()
        save_settings(**{key: round(took)})
        done.append((path, s, took))
    progress(0.97, desc="Przygotowuję podgląd…")
    path = done[-1][0]
    lines = [f"`{p.name}` (seed {s}, {int(t) // 60} min {int(t) % 60:02d} s)" for p, s, t in done]
    msg = ("Siatka z 4 ujęć gotowa: " + lines[0] if n == 1 else
           f"Gotowe warianty ({n}). Na podglądzie ostatni, pozostałe wybierz z listy zapisanych siatek:  \n"
           + "  \n".join(f"- {line}" for line in lines))
    return (view_of(path), str(path), msg, str(path),
            [(str(p), gallery.VIEW_LABELS[name]) for name, p in prepared.items()])


def use_uploaded(file):
    if not file:
        return gr.update(), gr.update(), "", None, gr.update()
    src = Path(file)
    if src.suffix.lower() in IMAGE_SUFFIXES:
        raise gr.Error("To jest obraz, a to pole przyjmuje gotową siatkę 3D. Obraz przeciągnij do pola "
                       "„Obraz dla TRELLIS” obok.")
    if src.suffix.lower() not in mesh.SUFFIXES:
        raise gr.Error("Obsługiwane pliki: GLB, GLTF, OBJ, PLY, STL.")
    try:
        mesh.check_complete(src)
    except ValueError as e:
        raise gr.Error(f"{e} Przy dużych plikach lepiej skopiować go do app/data/meshes i wybrać z listy zapisanych.") from e
    dst = free_name(MESHES / src.name, src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copyfile(src, dst)
    return view_of(dst), str(dst), f"Wczytano własną siatkę: `{dst.name}`", str(dst), gr.update(choices=saved_meshes())


def free_name(target: Path, src: Path) -> Path:
    """``target`` if it is free or already holds the same file, else ``name-2``, ``name-3``…

    Never overwrites: an existing mesh may be the only copy of a long generation."""
    n = 1
    candidate = target
    while candidate.exists():
        if candidate.stat().st_size == src.stat().st_size and filecmp.cmp(candidate, src, shallow=False):
            return candidate
        n += 1
        candidate = target.with_name(f"{target.stem}-{n}{target.suffix}")
    return candidate


# --- saved meshes and viewer previews ---------------------------------------------------------------

PREVIEWS = DATA / "previews"


def view_of(path: Path, z_up: bool = False) -> str:
    """Path for the 3D viewer: a light, smooth-shaded copy (big meshes do not render in the browser)."""
    try:
        return str(mesh.preview(Path(path), PREVIEWS / f"{Path(path).stem}{'-stl' if z_up else ''}-preview.glb", z_up=z_up))
    except Exception as e:  # noqa: BLE001 - the preview must never block the real work
        gr.Warning(f"Podgląd niedostępny ({type(e).__name__}), ale plik jest w porządku.")
        return None


def saved_meshes() -> list[tuple[str, str]]:
    files = [p for p in MESHES.glob("*") if p.is_file() and p.suffix.lower() in mesh.SUFFIXES]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    def label(p: Path) -> str:
        try:
            mesh.check_complete(p)
            bad = ""
        except ValueError:
            bad = " — USZKODZONY, niekompletny"
        return f"{p.name}  ({p.stat().st_size / 1e6:.0f} MB, {datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d %H:%M}){bad}"
    return [(label(p), p.name) for p in files]


def use_saved(name, progress=gr.Progress()):
    if not name:
        return gr.update(), gr.update(), "", gr.update()
    path = (MESHES / name).resolve()
    if path.parent != MESHES.resolve() or not path.is_file():
        raise gr.Error("Nie ma już tego pliku. Kliknij „Odśwież listę”.")
    try:
        mesh.check_complete(path)
    except ValueError as e:
        raise gr.Error(str(e)) from e
    progress(0.3, desc="Przygotowuję podgląd…")
    return view_of(path), str(path), f"Wybrano zapisaną siatkę: `{path.name}`", str(path)


# --- step 3: STL -----------------------------------------------------------------------------------

def make_stl(mesh_path, height, resolution_label, largest_only, smooth, detail_mm, wall_mm=1.0,
             progress=gr.Progress()):
    if not mesh_path or not Path(mesh_path).exists():
        raise gr.Error("Najpierw wygeneruj albo wczytaj siatkę w kroku 2.")
    progress(0.2, desc="Domykam siatkę, usuwam drobne detale i wygładzam…")
    src = Path(mesh_path)
    try:
        res = mesh.to_stl(src, STL / f"{src.stem}-{int(height)}mm.stl", height_mm=float(height),
                          resolution=mesh.RESOLUTIONS.get(resolution_label, 256), smooth=int(smooth),
                          y_up=src.suffix.lower() != ".stl", largest_only=largest_only,
                          remove_detail_mm=float(detail_mm or 0), min_wall_mm=float(wall_mm or 1.0))
    except ValueError as e:
        raise gr.Error(str(e)) from e
    return view_of(res.path, z_up=True), str(res.path), res.summary()


def app_version() -> str:
    """Short commit of this checkout (read from .git, no git needed), shown in the header."""
    git = ROOT.parent / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = head[5:]
            loose = git / ref
            if loose.exists():
                return loose.read_text(encoding="utf-8").strip()[:7]
            for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    return line[:7]
            return "?"
        return head[:7]
    except OSError:
        return "?"


# --- UI --------------------------------------------------------------------------------------------

def build() -> gr.Blocks:
    try:
        choices = species_choices()
        startup = f"{len(choices)} Aniimo w galerii."
    except OSError as e:
        choices, startup = [], f"Nie udało się pobrać listy Aniimo ({e}). Sprawdź internet i kliknij „Odśwież listę”."
    with gr.Blocks(title="Aniimo STL", head=DROP_JS, css=".hidden-drop { display: none !important; }" + monitor.CSS) as demo:
        gr.Markdown("# Aniimo STL\nUjęcia z [galerii aniimotools.dev](https://aniimotools.dev/gallery/) → siatka z TRELLIS → STL do druku. "
                    f"Modele należą do twórców gry Aniimo: tylko na własny użytek. · wersja `{app_version()}`")
        usage = gr.HTML(monitor.html())
        gr.Timer(2).tick(monitor.html, None, usage, show_progress="hidden", queue=False)
        shots_state = gr.State({})
        mesh_state = gr.State(None)
        drop_url = gr.Textbox(elem_id="drop-url", container=False, elem_classes="hidden-drop")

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
        shots_view = gr.Gallery(label="Ujęcia (kliknij, żeby wysłać do kroku 2, albo przeciągnij)", columns=5,
                                height=260, object_fit="contain", allow_preview=False)

        gr.Markdown("## 2 · Siatka 3D")
        with gr.Tabs():
            with gr.Tab("4 ujęcia (Pixal3D Multi-View)"):
                gr.Markdown("Przód, lewo, tył i prawo z kroku 1 idą naraz do Pixal3D w ComfyUI aplikacji Trellis2 + UltraTex. "
                            "Tył i boki są odtwarzane z prawdziwych ujęć, a nie zgadywane.")
                with gr.Row():
                    comfy_url = gr.Textbox(settings().get("comfy_url", ""), label="Adres ComfyUI (pusty = znajdź sam)",
                                           placeholder="http://127.0.0.1:…", scale=4)
                    pixal_check = gr.Button("Sprawdź Pixal3D", scale=1)
                pixal_msg = gr.Markdown()
                pixal_dl = gr.Button("Pobierz modele Pixal3D (około 7 GB)", visible=False)
                with gr.Row():
                    mv_res = gr.Radio([("1024 (szybciej, mniej VRAM)", 1024), ("1536 (więcej detali)", 1536)], value=1024,
                                      label="Rozdzielczość siatki")
                    mv_seed = gr.Number(-1, label="Seed (-1 = losowy)", precision=0)
                    mv_swap = gr.Checkbox(False, label="Zamień lewo z prawem (gdy wyjdzie lustrzane odbicie)")
                with gr.Row():
                    mv_quality = gr.Radio([("Standard", "standard"), ("Bardzo dokładnie (2× więcej kroków, 2× dłużej)", "fine")],
                                          value="standard", label="Jakość próbkowania")
                    mv_variants = gr.Slider(1, 8, value=1, step=1, label="Liczba wariantów",
                                            info="Każdy wariant z innym seedem. Wybierzesz najlepszy z listy zapisanych siatek.")
                rig_view = gr.Gallery(label="Tak ujęcia trafią do Pixal3D (ta sama skala, czarne tło)", columns=4,
                                      height=200, object_fit="contain", allow_preview=False)
                mv_btn = gr.Button("Generuj siatkę z 4 ujęć", variant="primary")
            with gr.Tab("Jedno ujęcie (TRELLIS.2)"):
                with gr.Row():
                    with gr.Column(scale=1):
                        src_img = gr.Image(type="filepath", image_mode="RGBA", sources=["upload", "clipboard"], height=300,
                                           label="Obraz dla TRELLIS: przeciągnij ujęcie albo własny obrazek", elem_id="src-img")
                    with gr.Column(scale=2):
                        view = gr.Radio([(gallery.VIEW_LABELS[v], v) for v in gallery.VIEWS], value="threequarter",
                                        label="Ujęcie z kroku 1 (najlepiej trzy czwarte albo przód)")
                        vram = gr.Radio([("Low VRAM (8–12 GB)", "low"), ("High VRAM (16 GB+)", "high")], value="low", label="Tryb")
                        faces = gr.Slider(50_000, 700_000, value=250_000, step=10_000, label="Liczba ścian")
                        seed = gr.Number(-1, label="Seed (-1 = losowy)", precision=0)
                gen_btn = gr.Button("Generuj siatkę w TRELLIS", variant="primary")
        with gr.Row():
            saved = gr.Dropdown(saved_meshes(), label="…albo wybierz zapisaną siatkę (z app/data/meshes)", scale=4)
            saved_refresh = gr.Button("Odśwież listę", size="sm", scale=1)
        upload = gr.File(label="…albo wczytaj gotową siatkę 3D z dysku (GLB/OBJ/PLY/STL)", height=90)
        gen_msg = gr.Markdown()
        with gr.Row():
            mesh_view = gr.Model3D(label="Siatka", height=380)
            mesh_file = gr.File(label="Plik siatki")

        gr.Markdown("## 3 · STL do druku")
        with gr.Row():
            height = gr.Number(80, label="Wysokość [mm]", minimum=10, maximum=500, precision=0)
            res = gr.Dropdown(list(mesh.RESOLUTIONS), value="Standard (256)", label="Szczegółowość")
            smooth = gr.Slider(0, 40, value=15, step=1, label="Wygładzanie (kanciastość)")
            detail = gr.Slider(0, 3, value=0.6, step=0.1, label="Usuń drobne detale (futro) [mm]",
                               info="Usuwa cienkie pasma (futro). Duże cienkie płaty, np. peleryna, zostają.")
            wall = gr.Slider(0.4, 3, value=1.0, step=0.1, label="Minimalna grubość ścianki [mm]",
                             info="Cienkie płaty (peleryna, kapelusz, uszy) dostają co najmniej taką grubość.")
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
        dl_btn.click(download, [sp, form, look, spin], [shots_view, dl_msg, shots_state, view, src_img]).then(
            preview_rig, [shots_state, mv_swap], rig_view)
        mv_swap.change(preview_rig, [shots_state, mv_swap], rig_view)
        pixal_check.click(check_pixal, comfy_url, [comfy_url, pixal_msg, pixal_dl])
        pixal_dl.click(download_pixal, comfy_url, [pixal_msg, pixal_dl])
        mv_btn.click(generate_multi, [shots_state, comfy_url, mv_swap, mv_res, mv_seed, mv_quality, mv_variants],
                     [mesh_view, mesh_file, gen_msg, mesh_state, rig_view]).then(
            lambda: gr.update(choices=saved_meshes()), None, saved)
        shots_view.select(on_shot_click, shots_state, [view, src_img])
        drop_url.input(on_shot_drop, [shots_state, drop_url], [view, src_img])
        view.input(on_view, [shots_state, view], src_img)
        shots_folder.click(lambda: open_folder(SHOTS), None, dl_msg)
        gen_btn.click(generate, [src_img, shots_state, view, url, vram, faces, seed],
                      [mesh_view, mesh_file, gen_msg, mesh_state]).then(
            lambda: gr.update(choices=saved_meshes()), None, saved)
        upload.upload(use_uploaded, upload, [mesh_view, mesh_file, gen_msg, mesh_state, saved])
        saved.input(use_saved, saved, [mesh_view, mesh_file, gen_msg, mesh_state])
        saved_refresh.click(lambda: gr.update(choices=saved_meshes()), None, saved)
        stl_btn.click(make_stl, [mesh_state, height, res, largest, smooth, detail, wall], [stl_view, stl_file, stl_msg])
        stl_folder.click(lambda: open_folder(STL), None, stl_msg)
    return demo


if __name__ == "__main__":
    for d in (SHOTS, MESHES, STL):
        d.mkdir(parents=True, exist_ok=True)
    port = int(os.environ.get("ANIIMO_STL_PORT", "7890"))
    build().queue().launch(server_name="127.0.0.1", server_port=port, allowed_paths=[str(DATA)], inbrowser=False)
