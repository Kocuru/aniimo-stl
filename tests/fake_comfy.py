"""Stand-in for ComfyUI: /system_stats, /object_info, /internal/folder_paths, /upload/image, /prompt,
/history, /view. A 'prompt' returns a box GLB after --delay seconds (default 0).
python tests/fake_comfy.py [port] [--delay N] [--no-models]
"""
import json
import sys
import tempfile
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import trimesh

ROOT = Path(tempfile.gettempdir()) / "fake-comfy"
MODELS = ROOT / "models"
PROMPTS = {}
HAVE_MODELS = "--no-models" not in sys.argv
DELAY = float(sys.argv[sys.argv.index("--delay") + 1]) if "--delay" in sys.argv else 0.0


def object_info():
    names = {"UNETLoader": ("unet_name", "pixal3d_multiview_int8_convrot.safetensors"),
             "CLIPVisionLoader": ("clip_name", "dino_v3_L_naf_fp32.safetensors"),
             "VAELoader": ("vae_name", "trellis_2_shape_vae_bf16.safetensors")}
    info = {node: {"input": {"required": {field: [[file] if HAVE_MODELS else []]}}} for node, (field, file) in names.items()}
    info["Pixal3DMultiViewConditioning"] = {"input": {}}
    return info


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/system_stats":
            return self.send(200, {"system": {"comfyui_version": "0.99.0-fake", "argv": ["main.py"]},
                                   "devices": [{"vram_total": 10 * 2**30}]})
        if u.path == "/object_info":
            return self.send(200, object_info())
        if u.path == "/internal/folder_paths":
            return self.send(200, {k: [str(MODELS / k)] for k in ("diffusion_models", "clip_vision", "vae")})
        if u.path.startswith("/history/"):
            pid = u.path.rsplit("/", 1)[1]
            ready = pid in PROMPTS and time.time() >= PROMPTS[pid].get("_ready", 0)
            return self.send(200, {pid: {k: v for k, v in PROMPTS[pid].items() if k != "_ready"}} if ready else {})
        if u.path == "/view":
            q = parse_qs(u.query)
            return self.send(200, (ROOT / "output" / q["subfolder"][0] / q["filename"][0]).read_bytes(), "model/gltf-binary")
        self.send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if self.path == "/upload/image":
            import re
            name = re.search(rb'filename="([^"]+)"', body).group(1).decode()
            start = body.index(b"\r\n\r\n") + 4
            (ROOT / "input").mkdir(parents=True, exist_ok=True)
            (ROOT / "input" / name).write_bytes(body[start:body.rindex(b"\r\n--")])
            return self.send(200, {"name": name, "subfolder": "", "type": "input"})
        if self.path == "/prompt":
            prompt = json.loads(body)["prompt"]
            if "Pixal3DMultiViewConditioning" not in {n["class_type"] for n in prompt.values()}:
                return self.send(400, {"error": "no Pixal3D node"})
            pid = uuid.uuid4().hex
            out = ROOT / "output" / "aniimo-stl"
            out.mkdir(parents=True, exist_ok=True)
            trimesh.creation.box([0.8, 0.5, 0.4]).export(out / "pixal3d_00001_.glb")
            PROMPTS[pid] = {"status": {"status_str": "success", "completed": True}, "_ready": time.time() + DELAY,
                            "outputs": {"save": {"3d": [{"filename": "pixal3d_00001_.glb", "subfolder": "aniimo-stl", "type": "output"}]}}}
            return self.send(200, {"prompt_id": pid})
        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    args = [a for i, a in enumerate(sys.argv[1:], 1) if sys.argv[i - 1] != "--delay"]
    port = int(next((a for a in args if a.isdigit()), "8199"))
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
