"""Aniimo gallery (https://aniimotools.dev/gallery/): list of Aniimo and their ready-made renders.

The site keeps all models in ``/gallery/data.json``; renders live on a CDN under fixed paths:

  {CDN}/stage/<model>/<view>/<look>[-halo].webp?v=<hash>   5 angle shots (transparent background)
  {CDN}/spin/<model>/s000..s345/normal.webp                24-frame turntable, Common look only
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

SITE = "https://aniimotools.dev"
CDN = "https://3d.aniimotools.dev"
VIEWS = ["front", "threequarter", "right", "back", "left"]
VIEW_LABELS = {"front": "Przód", "threequarter": "Trzy czwarte", "right": "Prawo", "back": "Tył", "left": "Lewo"}
LOOKS = ["normal", "umbral"] + [f"sparkling-{i}" for i in range(1, 13)]
SPIN_FRAMES = 24
HEADERS = {"User-Agent": "Mozilla/5.0 (aniimo-stl personal app)"}


@dataclass
class Form:
    slug: str
    name: str
    model: str
    version: str
    looks: list[str]
    no_halo: bool = False


@dataclass
class Species:
    slug: str
    name: str
    number: int | None
    forms: list[Form] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.name} (#{self.number:03d})" if self.number else self.name


def get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def form_slug(raw: dict) -> str:
    if raw.get("c") == "base":
        return "base"
    return "-".join(str(raw.get("n") or "").lower().split()) or str(raw.get("k") or "form")


def parse_species(data: dict) -> list[Species]:
    out = []
    for s in data.get("species") or []:
        forms = []
        for f in s.get("f") or []:
            if not f.get("d"):
                continue
            model, _, version = str(f["d"]).partition("~")
            mask = int(f.get("l") or 0)
            looks = [look for i, look in enumerate(LOOKS) if (mask >> i) & 1]
            forms.append(Form(form_slug(f), str(f.get("n") or model), model, version, looks, bool(f.get("nh"))))
        if forms:
            out.append(Species(str(s["s"]), str(s.get("n") or s["s"]), s.get("no"), forms))
    return out


def load_species(cache: Path | None = None, max_age_h: float = 24) -> list[Species]:
    """Species list from the site, cached on disk (falls back to the cache when offline)."""
    if cache and cache.exists() and time.time() - cache.stat().st_mtime < max_age_h * 3600:
        return parse_species(json.loads(cache.read_text(encoding="utf-8")))
    try:
        raw = get(f"{SITE}/gallery/data.json")
    except (urllib.error.URLError, OSError):
        if cache and cache.exists():
            return parse_species(json.loads(cache.read_text(encoding="utf-8")))
        raise
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(raw)
    return parse_species(json.loads(raw))


def stage_url(form: Form, view: str, look: str, halo: bool = False) -> str:
    suffix = "-halo" if halo and not form.no_halo else ""
    return f"{CDN}/stage/{form.model}/{view}/{look}{suffix}.webp" + (f"?v={form.version}" if form.version else "")


def spin_url(form: Form, frame: int) -> str:
    return f"{CDN}/spin/{form.model}/s{frame * 360 // SPIN_FRAMES:03d}/normal.webp"


def save_png(data: bytes, target: Path) -> None:
    from PIL import Image
    target.parent.mkdir(parents=True, exist_ok=True)
    Image.open(BytesIO(data)).convert("RGBA").save(target)


def download_shots(species: Species, form: Form, look: str, root: Path, spin: bool = False, halo: bool = False,
                   delay: float = 0.2, progress=None) -> dict:
    """Download the 5 angle shots (and optionally the turntable) as PNG. Returns paths and counts."""
    if look not in form.looks:
        raise ValueError(f"{species.name} / {form.name}: wygląd '{look}' niedostępny")
    folder = root / species.slug / form.slug / look
    jobs = [(view, stage_url(form, view, look, halo), folder / f"{view}.png") for view in VIEWS]
    if spin:
        spin_dir = root / species.slug / form.slug / "spin"
        jobs += [(f"spin {i}", spin_url(form, i), spin_dir / f"s{i * 360 // SPIN_FRAMES:03d}.png")
                 for i in range(SPIN_FRAMES)]
    saved = skipped = missing = 0
    shots: dict[str, Path] = {}
    for n, (label, url, target) in enumerate(jobs):
        if progress is not None:
            progress((n + 1) / len(jobs), desc=f"Pobieram {label}")
        if not target.exists():
            try:
                save_png(get(url), target)
                saved += 1
            except urllib.error.HTTPError:
                missing += 1
                if label.startswith("spin"):
                    break
                continue
            finally:
                time.sleep(delay)
        else:
            skipped += 1
        if label in VIEWS:
            shots[label] = target
    return {"folder": folder, "shots": shots, "saved": saved, "skipped": skipped, "missing": missing}
