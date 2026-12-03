"""HISTORICAL manuscript-4b FSM, not the deployed dev policy.
The actual pose/bbox/rider/continuity task is loaded by production.py.

Research variants use recorded FSM observation time in milliseconds. repo_tracker is a separate
state-only adapter used by unit tests; production.py implements full-task replay.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

import cv2
import numpy as np


@dataclass
class FsmParams:
    overlap_threshold: float = 0.15   # τ
    min_inside_frames: int = 3        # N
    intrusion_dwell_ms: int = 1000    # T_d
    event_cooldown_ms: int = 5000     # T_c
    roi_exit_frames: int = 5          # M
    track_lost_frames: int = 30       # L
    reset_dwell_on_miss: bool = False  # True = biến thể C3


class _Rec:
    __slots__ = ("state", "inside", "outside", "first", "last_event", "last_seen", "armed")

    def __init__(self):
        self.state = "OUTSIDE"; self.inside = 0; self.outside = 0
        self.first: Optional[float] = None; self.last_event: Optional[float] = None
        self.last_seen = 0; self.armed = True


class Tracker:
    """Historical 4b tracker; never a claim of current dev equivalence."""

    def __init__(self, p: FsmParams):
        self.p = p
        self.t: Dict[int, _Rec] = {}

    def tick(self, frame_index: int, now_ms: float, obs: Dict[int, bool]) -> set:
        emit = set()
        p = self.p
        for tid, inside in obs.items():
            r = self.t.get(tid)
            if r is None:
                r = _Rec(); self.t[tid] = r
            r.last_seen = frame_index
            if inside:
                r.inside += 1; r.outside = 0
                if r.state in ("OUTSIDE", "EXITED"):
                    r.state = "ENTERING"; r.first = now_ms
                if r.state == "ENTERING":
                    ok_f = r.inside >= max(1, p.min_inside_frames)
                    base = r.first if r.first is not None else now_ms
                    ok_d = (now_ms - base) >= max(0, p.intrusion_dwell_ms)
                    if ok_f and ok_d:
                        r.state = "INSIDE"
                        cool = r.last_event is None or (now_ms - r.last_event) >= max(0, p.event_cooldown_ms)
                        if r.armed and cool:
                            r.last_event = now_ms; r.armed = False; emit.add(tid)
            else:
                r.outside += 1; r.inside = 0
                if p.reset_dwell_on_miss and r.state == "ENTERING":
                    r.state = "OUTSIDE"; r.first = None
                if r.state in ("INSIDE", "ENTERING") and r.outside >= max(1, p.roi_exit_frames):
                    r.state = "EXITED"; r.armed = True; r.first = None
        lim = max(1, p.track_lost_frames)
        for tid in [k for k, r in self.t.items() if frame_index - r.last_seen > lim]:
            self.t.pop(tid, None)
        return emit


def _load_repo_state(repo: str):
    """Nạp riêng tệp state.py (Python thuần) – không kéo theo task.py / mô hình của AI-Cam."""
    import importlib.util
    path = Path(repo) / "ai-cam" / "app" / "tasks" / "intrusion" / "state.py"
    spec = importlib.util.spec_from_file_location("mai_bench_repo_state", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # cần cho dataclass
    spec.loader.exec_module(mod)
    return mod.IntrusionConfig, mod.IntrusionTracker


def repo_tracker(repo: str, p: FsmParams):
    """Native state-only adapter for equivalence tests; not a research C2 override."""
    IntrusionConfig, IntrusionTracker = _load_repo_state(repo)

    cfg = IntrusionConfig(overlap_threshold=p.overlap_threshold, min_inside_frames=p.min_inside_frames,
                          intrusion_dwell_ms=p.intrusion_dwell_ms, event_cooldown_ms=p.event_cooldown_ms,
                          roi_exit_frames=p.roi_exit_frames, track_lost_frames=p.track_lost_frames)
    real = IntrusionTracker(cfg)

    class _W:
        def __init__(self):
            self.real=real
            self.decisions={}

        def tick(self, k, now_ms, obs, reliable_ids=None):
            self.decisions = real.tick(k, now_ms, obs,reliable_ids)
            return {tid for tid, dec in self.decisions.items() if dec.emit}
    return _W()


# ── hình học (giống geometry.py) ──────────────────────────────────────────
class Roi:
    def __init__(self, polygon_norm, width: int, height: int):
        self.w, self.h = int(width), int(height)
        pts = np.array([[[x * self.w, y * self.h]] for x, y in polygon_norm], dtype=np.float32)
        self.px = pts
        self.mask = np.zeros((self.h, self.w), dtype=np.uint8)
        cv2.fillPoly(self.mask, [pts.reshape(-1, 1, 2).astype(np.int32)], 255)

    def clamp(self, box):
        x1, y1, x2, y2 = (float(v) for v in box)
        x1 = int(max(0, min(self.w - 1, x1))); y1 = int(max(0, min(self.h - 1, y1)))
        x2 = int(max(0, min(self.w - 1, x2))); y2 = int(max(0, min(self.h - 1, y2)))
        if x2 <= x1 or y2 <= y1:
            return None
        return x1, y1, x2, y2

    def overlap(self, box) -> float:
        c = self.clamp(box)
        if c is None:
            return 0.0
        x1, y1, x2, y2 = c
        crop = self.mask[y1:y2, x1:x2]
        return float(cv2.countNonZero(crop)) / float(crop.size) if crop.size else 0.0

    def foot_inside(self, box) -> bool:
        x1, y1, x2, y2 = (float(v) for v in box)
        return cv2.pointPolygonTest(self.px, ((x1 + x2) / 2.0, y2), False) >= 0.0

    def touches_bottom(self, box, margin: int = 2) -> bool:
        return float(box[3]) >= self.h - 1 - margin


def load_roi_json(path: str):
    """Chấp nhận [{"x":..,"y":..}], [[x,y]] hoặc {"roiPolygon":[...]} như AI-Cam."""
    import json
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("roiPolygon") or data.get("roi") or data.get("polygon")
    pts = []
    for it in data:
        if isinstance(it, dict):
            pts.append((float(it["x"]), float(it["y"])))
        else:
            pts.append((float(it[0]), float(it[1])))
    if len(pts) < 3:
        raise ValueError(f"ROI không hợp lệ: {path}")
    if not np.isfinite(pts).all() or any(not (0<=x<=1 and 0<=y<=1) for x,y in pts):
        raise ValueError('ROI coordinates must be finite and normalized; do not silently clamp an export')
    if abs(cv2.contourArea(np.asarray(pts,dtype=np.float32)))<=1e-9:raise ValueError('ROI has zero area')
    return pts
