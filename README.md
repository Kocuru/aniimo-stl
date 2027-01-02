# Aniimo STL

A small Pinokio app: pick an Aniimo from the [aniimotools.dev gallery](https://aniimotools.dev/gallery/),
download its ready-made renders, send one to TRELLIS.2 for a 3D mesh, and turn the mesh into an STL
ready for a 3D printer.

Only TRELLIS (a separate app) uses AI. Downloading the renders and making the STL are plain HTTP and
deterministic geometry.

## What it does

1. **Renders**: the 5 angle shots of a form (front, three-quarter, right, back, left) as PNG with a
   transparent background, optionally a 24-frame 360° turntable. They are cached in `app/data/shots`.
2. **Mesh**, two modes:
   - **4 shots (Pixal3D Multi-View)**, default: front, left, back and right go together to Pixal3D in
     the private ComfyUI of the [Trellis2 + UltraTex](https://github.com/hoodtronik/UltraTex-Pinokio)
     app (ComfyUI core nodes, 0.34+). The shots are re-scaled to the same object height and framed on a
     1024 px black square, as the Pixal3D rig expects. Shape only, no textures. The app finds the ComfyUI
     port by itself and can download the Pixal3D models (about 7 GB) into ComfyUI's model folders.
   - **1 shot (TRELLIS.2)**: sends the chosen shot to the same app's Gradio API (`/generate_mesh`).
   You can also load your own GLB/OBJ/PLY/STL.
3. **STL**: keeps the geometry only, converts Y-up to Z-up, closes the mesh with a voxel remesh
   (watertight, no inner faces), smooths it, scales it to the height in mm and puts it on the bed.
   Generated meshes are often open shells: holes up to about 16% of the model size are sealed and the
   inside is filled, thin sheets (capes, hats) get a minimum wall thickness, and fur strands thinner
   than the "Usuń drobne detale" value are removed.
   Shows the size, face count, whether it is watertight and the volume.

## Requirements

- Windows with [Pinokio](https://pinokio.co).
- For step 2: the **Trellis2 + UltraTex** app installed and started in Pinokio on the same machine.
  On a 10–12 GB GPU (e.g. RTX 3080) use **Low VRAM**.

## Install

1. In Pinokio: **Discover → Download from URL**, paste this repository's URL (or copy this folder to
   `pinokio\api\aniimo-stl`).
2. Open the app and click **Install** (a few minutes: Gradio, trimesh, scikit-image).
3. Click **Start**, then **Open Aniimo STL**.

## Use

1. Choose the Aniimo, form and look, click **Pobierz ujęcia**.
2. Start Trellis2 + UltraTex in Pinokio.
   - **4 ujęcia**: click **Sprawdź Pixal3D** (finds ComfyUI, checks the version and the models). The first
     time, click **Pobierz modele Pixal3D**, then restart Trellis2 + UltraTex so ComfyUI sees them. Check
     the preview of the 4 prepared views, click **Generuj siatkę z 4 ujęć**. If the result looks mirrored,
     tick "Zamień lewo z prawem". Use 1024 on a 10–12 GB GPU.
   - **Jedno ujęcie**: open **Połączenie z TRELLIS**, click **Sprawdź połączenie**, pick the shot
     (three-quarter works best), Low VRAM, about 250k faces, click **Generuj siatkę w TRELLIS**.
3. Set the height in mm and the detail level, click **Zrób STL**. Download the STL or open the folder
   (`app/data/stl`).

Tips for printing: small figures (under about 60 mm) lose claws and horns. Translucent effects
(ghost heads, flames) come out as soft solid shapes. "Tylko największa bryła" drops loose crumbs; if a
real part goes missing, turn it off or raise the detail.

## Development

```powershell
python -m venv app\env
app\env\Scripts\pip install -r app\requirements.txt pytest
app\env\Scripts\python -m pytest -q
app\env\Scripts\python tests\fake_trellis.py 7861   # stand-in for TRELLIS with the same API
app\env\Scripts\python tests\fake_comfy.py 8199     # stand-in for ComfyUI (Pixal3D mode)
cd app; env\Scripts\python app.py                   # http://127.0.0.1:7890
```

## Licences and content

The Aniimo models and renders belong to the game's creators; aniimotools.dev is a fan site. Use the
downloads for personal prints only and do not publish the meshes. TRELLIS.2 is MIT. Pixal3D's code is
MIT, but its Hugging Face model card is gated for the EU and the licence of the weights is not clarified
upstream (TencentARC/Pixal3D#33).
