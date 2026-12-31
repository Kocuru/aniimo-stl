# Aniimo STL

A small Pinokio app: pick an Aniimo from the [aniimotools.dev gallery](https://aniimotools.dev/gallery/),
download its ready-made renders, send one to TRELLIS.2 for a 3D mesh, and turn the mesh into an STL
ready for a 3D printer.

Only TRELLIS (a separate app) uses AI. Downloading the renders and making the STL are plain HTTP and
deterministic geometry.

## What it does

1. **Renders**: the 5 angle shots of a form (front, three-quarter, right, back, left) as PNG with a
   transparent background, optionally a 24-frame 360° turntable. They are cached in `app/data/shots`.
2. **Mesh**: sends the chosen shot to the
   [Trellis2 + UltraTex](https://github.com/hoodtronik/UltraTex-Pinokio) Pinokio app (`/generate_mesh`,
   untextured). Textures are not needed for STL, so UltraTex is skipped. You can also load your own
   GLB/OBJ/PLY/STL.
3. **STL**: keeps the geometry only, converts Y-up to Z-up, closes the mesh with a voxel remesh
   (watertight, no inner faces), smooths it, scales it to the height in mm and puts it on the bed.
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
2. Start Trellis2 + UltraTex in Pinokio. In the app, open **Połączenie z TRELLIS** and click
   **Sprawdź połączenie** (it finds TRELLIS on ports 7860–7870 by itself and remembers the address).
   Pick the shot (three-quarter works best), Low VRAM, about 250k faces, click **Generuj siatkę w TRELLIS**.
   The first run downloads the TRELLIS models (about 9 GB) and takes longer.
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
cd app; env\Scripts\python app.py                   # http://127.0.0.1:7890
```

## Licences and content

The Aniimo models and renders belong to the game's creators; aniimotools.dev is a fan site. Use the
downloads for personal prints only and do not publish the meshes. TRELLIS.2 is MIT.
