"""Pixal3D multi-view through ComfyUI's core nodes (ComfyUI 0.34+), shape only (no textures).

Uses the private ComfyUI inside the 'Trellis2 + UltraTex' Pinokio app: the workflow is the shape path
of the official template 'Pixal3D: Multi Views to 3D' (Comfy-Org/workflow_templates,
3d_pixal3d_multi_views.json) with its sampler settings, ending in SaveGLB.
"""
from __future__ import annotations

import json
import shutil
import socket
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

NODE = "Pixal3DMultiViewConditioning"
HF = "https://huggingface.co"
MODELS = {  # ComfyUI folder -> (file name, download URL, approx. size in GB)
    "diffusion_models": ("pixal3d_multiview_int8_convrot.safetensors",
                         f"{HF}/Comfy-Org/Pixal3D/resolve/main/diffusion_models/pixal3d_multiview_int8_convrot.safetensors", 5.2),
    "clip_vision": ("dino_v3_L_naf_fp32.safetensors",
                    f"{HF}/Comfy-Org/Pixal3D/resolve/main/clip_vision/dino_v3_L_naf_fp32.safetensors", 1.1),
    "vae": ("trellis_2_shape_vae_bf16.safetensors",
            f"{HF}/Comfy-Org/Pixal3D/resolve/main/vae/trellis_2_shape_vae_bf16.safetensors", 1.0),
}
LOADERS = {"diffusion_models": ("UNETLoader", "unet_name"), "clip_vision": ("CLIPVisionLoader", "clip_name"),
           "vae": ("VAELoader", "vae_name")}


class ComfyError(RuntimeError):
    pass


SUBFOLDER = "aniimo-stl"  # where SaveGLB writes in ComfyUI's output folder; only files here are moved


# --- finding ComfyUI -----------------------------------------------------------------------------------

def is_comfy(url: str, timeout: float = 2) -> bool:
    try:
        r = httpx.get(f"{url.rstrip('/')}/system_stats", timeout=timeout)
        return r.status_code == 200 and "comfyui_version" in r.text
    except httpx.HTTPError:
        return False


def _open_ports(start: int = 1024, end: int = 65535, skip: set[int] = frozenset()) -> list[int]:
    def probe(port):
        with socket.socket() as s:
            s.settimeout(0.05)
            return port if s.connect_ex(("127.0.0.1", port)) == 0 else None
    with ThreadPoolExecutor(256) as pool:
        return [p for p in pool.map(probe, (p for p in range(start, end + 1) if p not in skip)) if p]


def find_url(preferred: str | None = None, skip_ports: set[int] = frozenset()) -> str | None:
    """The given URL if it is ComfyUI, else the first local port that answers like ComfyUI.

    The Pinokio app picks a free port for its ComfyUI at every start, so the port is searched for."""
    if preferred and is_comfy(preferred):
        return preferred.rstrip("/")
    for port in [8188, *[p for p in _open_ports(skip=set(skip_ports)) if p != 8188]]:
        url = f"http://127.0.0.1:{port}"
        if is_comfy(url, timeout=1):
            return url
    return None


# --- setup check and model download ---------------------------------------------------------------------

def _get(url: str, path: str, timeout: float = 30) -> dict:
    r = httpx.get(f"{url.rstrip('/')}{path}", timeout=timeout)
    r.raise_for_status()
    return r.json()


def check(url: str) -> dict:
    """{'version', 'node': bool, 'missing': {folder: file}, 'vram_gb'}."""
    stats = _get(url, "/system_stats")
    info = _get(url, "/object_info", timeout=60)
    missing = {}
    for folder, (file, _, _) in MODELS.items():
        node, field = LOADERS[folder]
        choices = ((info.get(node) or {}).get("input", {}).get("required", {}).get(field) or [[]])[0]
        if isinstance(choices, str) or file not in (choices or []):
            missing[folder] = file
    devices = stats.get("devices") or [{}]
    return {"version": (stats.get("system") or {}).get("comfyui_version", "?"), "node": NODE in info,
            "missing": missing, "vram_gb": round((devices[0].get("vram_total") or 0) / 2**30, 1)}


def model_dir(url: str, folder: str) -> Path:
    paths = _get(url, "/internal/folder_paths").get(folder)
    candidates = [p for p in (paths[0] if paths and isinstance(paths[0], list) else paths) or [] if isinstance(p, str)]
    if not candidates:
        raise ComfyError(f"ComfyUI nie podał folderu dla '{folder}'.")
    # prefer models/<folder> over legacy aliases (diffusion_models also lists models/unet first)
    return Path(next((p for p in candidates if Path(p).name == folder), candidates[0]))


def download_models(url: str, folders, progress=None) -> list[Path]:
    """Download the missing Pixal3D models straight into the ComfyUI model folders (resumable .part files)."""
    done = []
    for folder in folders:
        file, src, _ = MODELS[folder]
        target = model_dir(url, folder) / file
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(target.suffix + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        with httpx.stream("GET", src, headers=headers, follow_redirects=True, timeout=120) as r:
            if r.status_code == 416:
                pass
            elif r.status_code not in (200, 206):
                raise ComfyError(f"Pobieranie {file}: HTTP {r.status_code}")
            else:
                if r.status_code == 200:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                with open(part, "ab" if have else "wb") as fh:
                    for chunk in r.iter_bytes(1 << 20):
                        fh.write(chunk)
                        have += len(chunk)
                        if progress is not None and total:
                            progress(have / total, desc=f"Pobieram {file}: {have / 2**30:.1f} / {total / 2**30:.1f} GB")
        part.replace(target)
        done.append(target)
    return done


# --- workflow ---------------------------------------------------------------------------------------------

QUALITY_STEPS = {"standard": (12, 20, 12), "fine": (24, 40, 24)}  # structure, shape, upsampled shape


def workflow(images: dict[str, str], seed: int = 42, resolution: int = 1024, fov: float = 20.0,
             quality: str = "standard") -> dict:
    """API-format workflow: uploaded view images (rig name -> ComfyUI input file name) -> GLB.

    ``quality``: "standard" uses the sampling steps of the official template, "fine" twice as many
    (cleaner surfaces, about twice the time, same VRAM)."""
    ss_steps, sh_steps, hr_steps = QUALITY_STEPS[quality]
    unet, clip, vae = (MODELS[f][0] for f in ("diffusion_models", "clip_vision", "vae"))
    wf = {
        "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": clip}},
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
        # structure stage model: CFG override + rescale + SD3 sampling shift (as in the template)
        "ss_cfg": {"class_type": "CFGOverride", "inputs": {"model": ["unet", 0], "cfg": 1.0, "start_percent": 0.667, "end_percent": 1.0}},
        "ss_rescale": {"class_type": "RescaleCFG", "inputs": {"model": ["ss_cfg", 0], "multiplier": 0.7}},
        "ss_model": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["ss_rescale", 0], "shift": 5.0}},
        # shape stage model
        "sh_cfg": {"class_type": "CFGOverride", "inputs": {"model": ["unet", 0], "cfg": 1.0, "start_percent": 0.769, "end_percent": 1.0}},
        "sh_model": {"class_type": "RescaleCFG", "inputs": {"model": ["sh_cfg", 0], "multiplier": 0.5}},
        "cond": {"class_type": NODE, "inputs": {"clip_vision_model": ["clip", 0], "fov": float(fov)}},
        "empty": {"class_type": "EmptyTrellis2LatentStructure", "inputs": {"batch_size": 1}},
        "ss_sample": {"class_type": "KSampler", "inputs": {
            "model": ["ss_model", 0], "positive": ["cond", 0], "negative": ["cond", 1], "latent_image": ["empty", 0],
            "seed": int(seed) + 14, "steps": ss_steps, "cfg": 7.5, "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
        "structure": {"class_type": "VaeDecodeStructureTrellis2", "inputs": {"samples": ["ss_sample", 0], "vae": ["vae", 0], "resolution": "32"}},
        "shape_stage": {"class_type": "Trellis2ShapeStage", "inputs": {"positive": ["cond", 0], "negative": ["cond", 1], "voxel": ["structure", 0]}},
        "sh_sample": {"class_type": "KSampler", "inputs": {
            "model": ["sh_model", 0], "positive": ["shape_stage", 0], "negative": ["shape_stage", 1], "latent_image": ["shape_stage", 2],
            "seed": int(seed), "steps": sh_steps, "cfg": 7.5, "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
        "upsample": {"class_type": "Trellis2UpsampleStage", "inputs": {
            "positive": ["shape_stage", 0], "negative": ["shape_stage", 1], "shape_latent": ["sh_sample", 0],
            "vae": ["vae", 0], "target_resolution": int(resolution)}},
        "hr_sample": {"class_type": "KSampler", "inputs": {
            "model": ["sh_model", 0], "positive": ["upsample", 0], "negative": ["upsample", 1], "latent_image": ["upsample", 2],
            "seed": int(seed), "steps": hr_steps, "cfg": 7.5, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "decode": {"class_type": "VaeDecodeShapeTrellis", "inputs": {"samples": ["hr_sample", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveGLB", "inputs": {"mesh": ["decode", 0], "filename_prefix": f"{SUBFOLDER}/pixal3d"}},
    }
    for rig, name in images.items():
        wf[f"load_{rig}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        wf["cond"]["inputs"][rig] = [f"load_{rig}", 0]
    return wf


# --- running ----------------------------------------------------------------------------------------------

def upload(url: str, path: Path) -> str:
    name = f"aniimo-stl-{uuid.uuid4().hex[:8]}-{path.name}"
    with open(path, "rb") as fh:
        r = httpx.post(f"{url.rstrip('/')}/upload/image", files={"image": (name, fh, "image/png")},
                       data={"overwrite": "true"}, timeout=60)
    r.raise_for_status()
    data = r.json()
    return f"{data['subfolder']}/{data['name']}" if data.get("subfolder") else data["name"]


def _saved_files(outputs: dict):
    for node_out in (outputs or {}).values():
        for items in (node_out or {}).values():
            for item in items if isinstance(items, list) else []:
                if isinstance(item, dict) and str(item.get("filename", "")).lower().endswith((".glb", ".obj", ".ply")):
                    yield item


def _error_text(status: dict) -> str:
    for kind, data in status.get("messages") or []:
        if kind == "execution_error":
            return f"{data.get('node_type')}: {data.get('exception_message', '').strip()}"
    return json.dumps(status)[:300]


def _queued(base: str, prompt_id: str) -> bool:
    """True while the prompt waits in ComfyUI's queue (not running yet)."""
    try:
        q = httpx.get(f"{base}/queue", timeout=10).json()
    except (httpx.HTTPError, ValueError):
        return False
    return any(len(item) > 1 and item[1] == prompt_id for item in q.get("queue_pending") or [])


def comfy_dirs(url: str) -> tuple[Path | None, Path | None]:
    """ComfyUI's output and input folders on this machine, or None when they cannot be found.

    The app runs next to ComfyUI, so the result can be moved instead of copied. The folders come from
    ComfyUI's command line (--output-directory / --input-directory / --base-directory) or sit next to its
    models folder, as in a default install."""
    try:
        argv = (_get(url, "/system_stats").get("system") or {}).get("argv") or []
        root = model_dir(url, "vae").parent.parent
    except (httpx.HTTPError, ComfyError, ValueError):
        return None, None

    def arg(name):
        return Path(argv[argv.index(name) + 1]) if name in argv and argv.index(name) + 1 < len(argv) else None
    base = arg("--base-directory") or root
    out, inp = arg("--output-directory") or base / "output", arg("--input-directory") or base / "input"
    return (out if out.is_dir() else None), (inp if inp.is_dir() else None)


def _inside(path: Path, folder: Path) -> bool:
    try:
        return path.resolve().is_relative_to(folder.resolve())
    except OSError:
        return False


def _cleanup_inputs(input_dir: Path | None, names) -> None:
    """Remove the view images this app uploaded to ComfyUI's input folder (only our own files)."""
    for name in names if input_dir else []:
        p = input_dir / name
        if p.name.startswith("aniimo-stl-") and _inside(p, input_dir):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def _take_result(base: str, item: dict, out: Path, output_dir: Path | None) -> Path:
    """Move ComfyUI's saved GLB to ``out`` when it is on this machine (no second copy), else download it."""
    out.parent.mkdir(parents=True, exist_ok=True)
    local = output_dir / item.get("subfolder", "") / item["filename"] if output_dir else None
    if local and local.is_file() and _inside(local, output_dir / SUBFOLDER):
        shutil.move(str(local), str(out))
        return out
    q = urllib.parse.urlencode({"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                                "type": item.get("type", "output")})
    data = httpx.get(f"{base}/view?{q}", timeout=600)
    data.raise_for_status()
    part = out.with_suffix(out.suffix + ".part")
    part.write_bytes(data.content)
    expected = int(data.headers.get("Content-Length") or 0)
    if expected and part.stat().st_size != expected:
        part.unlink()
        raise ComfyError(f"Pobieranie siatki z ComfyUI przerwane ({len(data.content)} z {expected} bajtów). "
                         f"Plik jest w ComfyUI: output/{item.get('subfolder', '')}/{item['filename']}")
    part.replace(out)
    return out


def generate(url: str, views: dict[str, Path], out: Path, seed: int = 42, resolution: int = 1024,
             fov: float = 20.0, progress=None, timeout: float = 3600, expected_s: float = 180,
             quality: str = "standard") -> Path:
    """Upload the prepared views, run the workflow, move (or download) the GLB to ``out``.

    ComfyUI's own copy of the result and the uploaded views are removed afterwards, so nothing is
    stored twice."""
    base = url.rstrip("/")
    names = {rig: upload(base, p) for rig, p in views.items()}
    try:
        return _run(base, names, out, seed, resolution, fov, progress, timeout, expected_s, quality)
    finally:
        _cleanup_inputs(comfy_dirs(base)[1], names.values())


def _run(base, names, out, seed, resolution, fov, progress, timeout, expected_s, quality="standard") -> Path:
    wf = workflow(names, seed=seed, resolution=resolution, fov=fov, quality=quality)
    r = httpx.post(f"{base}/prompt", json={"prompt": wf, "client_id": uuid.uuid4().hex}, timeout=60)
    if r.status_code != 200:
        raise ComfyError(f"ComfyUI odrzucił workflow: {r.text[:800]}")
    prompt_id = r.json()["prompt_id"]
    started = time.time()
    while time.time() - started < timeout:
        time.sleep(2)
        hist = httpx.get(f"{base}/history/{prompt_id}", timeout=30).json().get(prompt_id)
        if progress is not None:
            elapsed = int(time.time() - started)
            where = "czeka w kolejce ComfyUI" if _queued(base, prompt_id) else "Pixal3D liczy siatkę na karcie"
            # the history API gives no real progress: estimate from the previous run at this resolution
            left = max(0, int(expected_s - elapsed))
            eta = f", zostało około {left // 60} min {left % 60:02d} s" if left else ", zaraz koniec"
            progress(min(0.95, 0.1 + 0.85 * elapsed / max(expected_s, 1)),
                     desc=f"{where}… {elapsed // 60} min {elapsed % 60:02d} s{eta}")
        if not hist:
            continue
        status = hist.get("status") or {}
        if status.get("status_str") == "error":
            raise ComfyError(f"Błąd w ComfyUI: {_error_text(status)}")
        if status.get("completed"):
            item = next(_saved_files(hist.get("outputs")), None)
            if not item:
                raise ComfyError("ComfyUI skończył, ale nie zapisał siatki.")
            return _take_result(base, item, out, comfy_dirs(base)[0])
    raise ComfyError("Przekroczony czas oczekiwania na ComfyUI.")
