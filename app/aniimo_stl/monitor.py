"""CPU, RAM and (NVIDIA) GPU usage for the status bar. GPU data comes from nvidia-smi, which the
NVIDIA driver installs; without it only CPU and RAM are shown."""
from __future__ import annotations

import shutil
import subprocess

import psutil

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_QUERY = "utilization.gpu,memory.used,memory.total,temperature.gpu,name"


def gpu() -> dict | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, f"--query-gpu={_QUERY}", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=5, creationflags=_NO_WINDOW).stdout.strip().splitlines()
        util, used, total, temp, name = [x.strip() for x in out[0].split(",", 4)]
        return {"util": int(float(util)), "used_gb": float(used) / 1024, "total_gb": float(total) / 1024,
                "temp": int(float(temp)), "name": name}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def snapshot() -> dict:
    mem = psutil.virtual_memory()
    return {"cpu": psutil.cpu_percent(interval=None), "ram_used_gb": (mem.total - mem.available) / 2**30,
            "ram_total_gb": mem.total / 2**30, "gpu": gpu()}


def _bar(label: str, percent: float, text: str) -> str:
    p = max(0.0, min(100.0, percent))
    color = "#e5484d" if p >= 95 else "#f5a524" if p >= 80 else "#46a758"
    return (f'<div class="mon-item"><div class="mon-label">{label}</div>'
            f'<div class="mon-track"><div class="mon-fill" style="width:{p:.0f}%;background:{color}"></div></div>'
            f'<div class="mon-text">{text}</div></div>')


def html(s: dict | None = None) -> str:
    s = s or snapshot()
    parts = [_bar("CPU", s["cpu"], f"{s['cpu']:.0f}%"),
             _bar("RAM", 100 * s["ram_used_gb"] / s["ram_total_gb"], f"{s['ram_used_gb']:.1f} / {s['ram_total_gb']:.0f} GB")]
    g = s["gpu"]
    if g:
        parts += [_bar("GPU", g["util"], f"{g['util']}% · {g['temp']}°C"),
                  _bar("VRAM", 100 * g["used_gb"] / g["total_gb"], f"{g['used_gb']:.1f} / {g['total_gb']:.0f} GB")]
    else:
        parts.append('<div class="mon-item mon-text">GPU: brak danych (nvidia-smi)</div>')
    return f'<div class="mon">{"".join(parts)}</div>'


CSS = """
.mon { display: flex; gap: 18px; flex-wrap: wrap; align-items: center; font-size: 13px; }
.mon-item { display: flex; align-items: center; gap: 6px; }
.mon-label { font-weight: 600; min-width: 38px; }
.mon-track { width: 110px; height: 8px; border-radius: 4px; background: rgba(127,127,127,.25); overflow: hidden; }
.mon-fill { height: 100%; transition: width .6s; }
.mon-text { opacity: .8; white-space: nowrap; }
"""
