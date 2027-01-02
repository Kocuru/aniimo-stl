"""Generated mesh (GLB/OBJ/PLY, e.g. from TRELLIS) -> printable STL. Deterministic geometry, no AI.

Steps: merge all parts (geometry only), Y-up -> Z-up, voxel remesh (closes holes, removes inner faces,
makes it watertight), Taubin smoothing, scale to the height in mm, centre on X/Y and put on the bed (Z = 0).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import trimesh
from skimage import measure

SUFFIXES = {".glb", ".gltf", ".obj", ".ply", ".stl"}
RESOLUTIONS = {"Zgrubnie (128)": 128, "Standard (256)": 256, "Dokładnie (384)": 384}


@dataclass
class StlResult:
    path: Path
    faces_in: int
    faces: int
    parts_dropped: int
    watertight: bool
    size_mm: tuple[float, float, float]
    volume_cm3: float | None
    megabytes: float

    def summary(self) -> str:
        x, y, z = self.size_mm
        lines = [f"**{self.path.name}**: {x} × {y} × {z} mm, {self.faces:,} ścian, {self.megabytes} MB".replace(",", " "),
                 "Szczelna bryła, gotowa do slicera." if self.watertight else "**Uwaga: siatka nie jest szczelna.**"]
        if self.volume_cm3:
            lines.append(f"Objętość {self.volume_cm3} cm³ (przy 100% wypełnienia).")
        if self.parts_dropped:
            lines.append(f"Pominięto {self.parts_dropped} małych, oddzielnych kawałków. Jeśli czegoś brakuje, "
                         "zwiększ szczegółowość albo wyłącz „tylko największa bryła”.")
        return "  \n".join(lines)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["path"] = str(self.path)
        return d


def check_complete(path: Path) -> None:
    """Raise ValueError when a GLB is cut off (e.g. an interrupted browser upload).

    A GLB header stores the total file length, so a truncated file is caught before any parsing."""
    if path.suffix.lower() != ".glb":
        return
    with open(path, "rb") as fh:
        head = fh.read(12)
    if len(head) < 12 or head[:4] != b"glTF":
        raise ValueError(f"{path.name} nie jest poprawnym plikiem GLB.")
    expected = int.from_bytes(head[8:12], "little")
    actual = path.stat().st_size
    if actual < expected:
        raise ValueError(f"{path.name} jest niekompletny ({actual / 1e6:.0f} z {expected / 1e6:.0f} MB). "
                         "Wczytywanie zostało przerwane albo plik jest uszkodzony.")


def load_geometry(path: Path) -> trimesh.Trimesh:
    check_complete(path)
    loaded = trimesh.load(path, force="scene")
    meshes = [g for g in loaded.dump() if isinstance(g, trimesh.Trimesh) and len(g.faces)]
    if not meshes:
        raise ValueError(f"{path.name}: brak trójkątów w pliku")
    mesh = trimesh.util.concatenate(meshes)
    return trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces, process=True)


def _morph(grid: np.ndarray, close_vox: float, open_vox: float) -> np.ndarray:
    """Closing (seal small gaps) -> fill inner holes -> opening (remove parts thinner than 2*open_vox).

    Uses distance transforms, so a radius costs the same time whatever its size."""
    from scipy import ndimage
    g = grid
    if close_vox > 0:
        dilated = g | (ndimage.distance_transform_edt(~g) <= close_vox)
        g = ndimage.distance_transform_edt(dilated) > close_vox
    g = ndimage.binary_fill_holes(g)
    if open_vox > 0:
        eroded = ndimage.distance_transform_edt(g) > open_vox
        if not eroded.any():
            raise ValueError("„Usuń drobne detale” jest za duże: nic nie zostało z bryły. Zmniejsz wartość.")
        g = eroded | (ndimage.distance_transform_edt(~eroded) <= open_vox)
    return g


def voxel_remesh(mesh: trimesh.Trimesh, resolution: int, mm_per_unit: float = 0.0,
                 remove_detail_mm: float = 0.0) -> trimesh.Trimesh:
    pitch = float(mesh.extents.max()) / resolution
    vox = mesh.voxelized(pitch).fill()
    open_vox = remove_detail_mm / (pitch * mm_per_unit) if remove_detail_mm and mm_per_unit else 0.0
    margin = int(np.ceil(max(1.5, open_vox))) + 2
    grid = np.pad(vox.matrix.astype(bool), margin)
    grid = _morph(grid, close_vox=1.5, open_vox=open_vox)
    verts, faces, _, _ = measure.marching_cubes(grid.astype(np.float32), level=0.5)
    verts = (verts - margin) * pitch + vox.translation
    return trimesh.Trimesh(vertices=verts, faces=faces, process=True)


def keep_parts(mesh: trimesh.Trimesh, largest_only: bool) -> tuple[trimesh.Trimesh, int]:
    parts = mesh.split(only_watertight=False)
    if len(parts) <= 1:
        return mesh, 0
    parts = sorted(parts, key=lambda m: len(m.faces), reverse=True)
    if largest_only:
        return parts[0], len(parts) - 1
    keep = [p for p in parts if len(p.faces) >= 0.01 * len(parts[0].faces)]
    return trimesh.util.concatenate(keep), len(parts) - len(keep)


def preview(src: Path, out: Path, target_faces: int = 200_000, z_up: bool = False) -> Path:
    """Light copy of a mesh for the browser viewer: decimated to about ``target_faces``, with smooth
    vertex normals so it does not look faceted. The full mesh is kept for the STL step.
    ``z_up``: the source is Z-up (our STL); the viewer is Y-up, so it is turned back for display."""
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    m = load_geometry(src)
    if len(m.faces) > target_faces:
        m = m.simplify_quadric_decimation(face_count=target_faces)
    if z_up:
        m.apply_transform(trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0]))
    out.parent.mkdir(parents=True, exist_ok=True)
    m.export(out, file_type="glb", include_normals=True)
    return out


def to_stl(src: Path, out: Path, height_mm: float = 80, resolution: int = 256, remesh: bool = True,
           smooth: int = 10, y_up: bool = True, largest_only: bool = True, remove_detail_mm: float = 0.0) -> StlResult:
    if not 1 <= height_mm <= 1000:
        raise ValueError("Wysokość musi być w zakresie 1–1000 mm")
    if not 32 <= resolution <= 600:
        raise ValueError("Szczegółowość musi być w zakresie 32–600")
    if not 0 <= remove_detail_mm <= 10:
        raise ValueError("„Usuń drobne detale” musi być w zakresie 0–10 mm")
    mesh = load_geometry(src)
    faces_in = len(mesh.faces)
    if y_up:
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))
    if remesh:
        mesh = voxel_remesh(mesh, resolution, mm_per_unit=height_mm / float(mesh.extents[2]),
                            remove_detail_mm=remove_detail_mm)
    mesh, dropped = keep_parts(mesh, largest_only)
    if smooth:
        trimesh.smoothing.filter_taubin(mesh, iterations=smooth)
    trimesh.repair.fix_normals(mesh)
    mesh.apply_scale(height_mm / float(mesh.extents[2]))
    lo, hi = mesh.bounds
    mesh.apply_translation([-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]])
    out.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(out)
    watertight = bool(mesh.is_watertight)
    return StlResult(out, faces_in, len(mesh.faces), dropped, watertight,
                     tuple(round(float(v), 1) for v in mesh.extents),
                     round(float(mesh.volume) / 1000, 1) if watertight else None,
                     round(out.stat().st_size / 1e6, 1))
