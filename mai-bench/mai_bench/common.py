"""Cấu hình, đọc/ghi dữ liệu dùng chung."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Iterator

import pandas as pd
import yaml

from .fsm import FsmParams

CONFIGS = ["C0", "C1", "C2", "C3", "C4", "C5"]


def load_config(path: str) -> dict:
    cfg = yaml.safe_load(open(path, encoding="utf-8"))
    base = Path(path).resolve().parent
    cfg["_base"] = str(base)
    return cfg


def p(cfg: dict, rel: str) -> Path:
    """Đường dẫn tương đối tính theo thư mục chứa file cấu hình."""
    q = Path(rel)
    return q if q.is_absolute() else Path(cfg["_base"]) / q


def out_dir(cfg: dict, *sub: str) -> Path:
    d = p(cfg, cfg["project"]["out_dir"]).joinpath(*sub)
    d.mkdir(parents=True, exist_ok=True)
    return d


def fsm_params(cfg: dict, **override) -> FsmParams:
    f = cfg["fsm"]
    prm = FsmParams(overlap_threshold=f["tau"], min_inside_frames=f["N"], intrusion_dwell_ms=f["Td_ms"],
                    event_cooldown_ms=f["Tc_ms"], roi_exit_frames=f["M"], track_lost_frames=f["L"])
    for k, v in override.items():
        setattr(prm, k, v)
    return prm


def videos(cfg: dict) -> pd.DataFrame:
    """videos.csv: video,phien,split,camera_id,roi_file[,frames_csv]"""
    df = pd.read_csv(p(cfg, cfg["data"]["videos_csv"]))
    need = {"video", "phien", "split", "camera_id", "roi_file"}
    miss = need - set(df.columns)
    if miss:
        raise SystemExit(f"videos.csv thiếu cột: {miss}")
    return df


def labels(cfg: dict) -> pd.DataFrame:
    """labels.csv: video,event_id,t_start_s,t_end_s,tang[,so_nguoi,ghi_chu]"""
    df = pd.read_csv(p(cfg, cfg["data"]["labels_csv"]))
    if "tang" not in df.columns:
        df["tang"] = "chan_ro"
    if "so_nguoi" not in df.columns:
        df["so_nguoi"] = 1
    v = videos(cfg)[["video", "phien", "split", "camera_id"]]
    return df.merge(v, on="video", how="left")


def negatives(cfg: dict) -> pd.DataFrame:
    path = cfg["data"].get("negatives_csv")
    if not path or not p(cfg, path).exists():
        return pd.DataFrame(columns=["video", "t_start_s", "t_end_s", "tang"])
    return pd.read_csv(p(cfg, path))


def det_path(cfg: dict, video: str) -> Path:
    import hashlib
    return out_dir(cfg, "detections") / (Path(video).stem + "-" + hashlib.sha256(video.encode()).hexdigest()[:12] + ".jsonl.gz")


def read_jsonl_gz(path: Path) -> Iterator[dict]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)
