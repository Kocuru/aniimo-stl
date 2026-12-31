"""Stand-in for the 'Trellis2 + UltraTex' app: same /generate_mesh API, returns a box GLB.

python tests/fake_trellis.py [port]
"""
import sys
import tempfile
from pathlib import Path

import gradio as gr
import trimesh

OUT = Path(tempfile.gettempdir()) / "fake-trellis"


def run_mesh(image, vram, preview, faces, seed):
    OUT.mkdir(exist_ok=True)
    glb = OUT / "mesh.glb"
    body = trimesh.creation.box([0.6, 1.0, 0.4])
    head = trimesh.creation.icosphere(radius=0.3).apply_translation([0, 0.7, 0])
    trimesh.Scene([body, head]).export(glb)
    return str(glb), str(glb), str(glb), f"fake mesh, vram={vram}, faces={faces}, image={Path(image).name}"


with gr.Blocks() as demo:
    image = gr.Image(type="filepath")
    vram = gr.Radio(["low", "high"], value="low")
    preview = gr.Checkbox()
    faces = gr.Number(700000)
    seed = gr.Number(-1)
    view, file, glb, status = gr.Model3D(), gr.File(), gr.Textbox(), gr.Markdown()
    gr.Button().click(run_mesh, [image, vram, preview, faces, seed], [view, file, glb, status], api_name="generate_mesh")

if __name__ == "__main__":
    demo.queue().launch(server_name="127.0.0.1", server_port=int(sys.argv[1]) if len(sys.argv) > 1 else 7861,
                        allowed_paths=[str(OUT)])
