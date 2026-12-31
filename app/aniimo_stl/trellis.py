"""Client for the 'Trellis2 + UltraTex' Pinokio app (https://github.com/hoodtronik/UltraTex-Pinokio).

Only the mesh step is used (``/generate_mesh``): image -> untextured GLB. Textures are not needed for STL.
Signature: generate_mesh(image, vram_mode "low"|"high", quick_preview bool, target_faces int, seed int)
-> [viewer, file, glb, status].
"""
from __future__ import annotations

import shutil
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:7860"
SCAN_PORTS = range(7860, 7871)
API = "/generate_mesh"


def _has_api(url: str, timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/gradio_api/info", timeout=timeout) as r:
            return API.lstrip("/") in r.read().decode("utf-8", "replace")
    except OSError:
        return False


def find_url(preferred: str | None = None) -> str | None:
    """The given URL if it serves /generate_mesh, else the first local port 7860-7870 that does."""
    if preferred and _has_api(preferred):
        return preferred.rstrip("/")
    for port in SCAN_PORTS:
        url = f"http://127.0.0.1:{port}"
        if url != (preferred or "").rstrip("/") and _has_api(url, timeout=0.5):
            return url
    return None


def _glb_path(result) -> Path | None:
    items = result if isinstance(result, (list, tuple)) else [result]
    for item in items:
        path = item.get("path") or item.get("value") if isinstance(item, dict) else item
        if isinstance(path, str) and path.lower().endswith((".glb", ".gltf", ".obj", ".ply")) and Path(path).exists():
            return Path(path)
    return None


def generate_mesh(url: str, image: Path, out: Path, vram: str = "low", faces: int = 250_000, seed: int = -1) -> tuple[Path, str]:
    """Send one image to TRELLIS, copy the returned GLB to ``out``. Returns (path, TRELLIS status text)."""
    from gradio_client import Client, handle_file
    client = Client(url, verbose=False)
    result = client.predict(handle_file(str(image)), vram if vram in ("low", "high") else "low", False,
                            int(faces), int(seed), api_name=API)
    glb = _glb_path(result)
    if glb is None:
        raise RuntimeError(f"TRELLIS nie zwrócił pliku siatki. Odpowiedź: {str(result)[:300]}")
    status = next((str(x) for x in reversed(result) if isinstance(x, str) and not x.lower().endswith(".glb")), "") \
        if isinstance(result, (list, tuple)) else ""
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(glb, out)
    return out, status
