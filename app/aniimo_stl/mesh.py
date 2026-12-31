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


def load_geometry(path: Path) -> trimesh.Trimesh:
    loaded = trimesh.load(path, force="scene")
    meshes = [g for g in loaded.dump() if isinstance(g, trimesh.Trimesh) and len(g.faces)]
    if not meshes:
        raise ValueError(f"{path.name}: brak trójkątów w pliku")
    mesh = trimesh.util.concatenate(meshes)
    return trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces, process=True)


def voxel_remesh(mesh: trimesh.Trimesh, resolution: int) -> trimesh.Trimesh:
    pitch = float(mesh.extents.max()) / resolution
    vox = mesh.voxelized(pitch).fill()
    grid = np.pad(vox.matrix, 1).astype(np.float32)
    verts, faces, _, _ = measure.marching_cubes(grid, level=0.5)
    verts = (verts - 1) * pitch + vox.translation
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


def to_stl(src: Path, out: Path, height_mm: float = 80, resolution: int = 256, remesh: bool = True,
           smooth: int = 10, y_up: bool = True, largest_only: bool = True) -> StlResult:
    if not 1 <= height_mm <= 1000:
        raise ValueError("Wysokość musi być w zakresie 1–1000 mm")
    if not 32 <= resolution <= 600:
        raise ValueError("Szczegółowość musi być w zakresie 32–600")
    mesh = load_geometry(src)
    faces_in = len(mesh.faces)
    if y_up:
        mesh.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0]))
    if remesh:
        mesh = voxel_remesh(mesh, resolution)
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
