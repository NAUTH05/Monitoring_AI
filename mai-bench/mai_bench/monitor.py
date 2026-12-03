"""Ghi tài nguyên hệ thống theo thời gian (Bảng 8): CPU, RAM, GPU.

python -m mai_bench monitor -c config.yaml --tag cams4 --interval 1
Dừng bằng Ctrl+C. Mỗi lần chạy ứng với một mức số camera (tag), ghi <out>/monitor/<tag>.csv
"""
from __future__ import annotations

import csv
import shutil
import subprocess
import time

import psutil

from .common import out_dir


def _gpu():
    if not shutil.which("nvidia-smi"):
        return None, None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3).stdout
        u, m = out.strip().splitlines()[0].split(",")
        return float(u), float(m)
    except Exception:
        return None, None


def run(cfg: dict, tag: str, interval: float = 1.0) -> None:
    import re
    if not re.fullmatch('[A-Za-z0-9_-]+',tag) or interval<=0:raise ValueError('Safe tag and positive interval required')
    path = out_dir(cfg, "monitor") / f"{tag}.csv"
    if path.exists():raise FileExistsError('Choose a new monitor trial tag')
    from .provenance import write_manifest
    write_manifest(cfg,'monitor',{'tag':tag,'interval_s':interval,'resource_scope':'whole host; GPU index 0'})
    print(f"[monitor] ghi {path} – Ctrl+C để dừng")
    psutil.cpu_percent(None)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_epoch", "tag", "cpu_pct", "ram_used_gb", "gpu_util_pct", "gpu_mem_mb"])
        try:
            while True:
                time.sleep(interval)
                g_u, g_m = _gpu()
                w.writerow([round(time.time(), 3), tag, psutil.cpu_percent(None),
                            round(psutil.virtual_memory().used / 2**30, 3), g_u, g_m])
                fh.flush()
        except KeyboardInterrupt:
            print("[monitor] dừng")
