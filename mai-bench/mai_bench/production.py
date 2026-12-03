"""Adapter to the checked-out task: spatial, association, continuity AND FSM.

Cached tracked detections are inputs, never guessed knees or synthetic rider
labels. Blank image pixels are unused by the real task's decision path.
"""
from __future__ import annotations

import logging
import math
import sys
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np

from .provenance import repo_root


def modules(cfg):
    root = repo_root(cfg)
    expected = root / "ai-cam"
    if "app" in sys.modules and not str(sys.modules["app"].__file__).startswith(str(expected)):
        raise RuntimeError("A different app package is loaded; use a separate process for this repository")
    sys.path.insert(0, str(expected))
    from app.config import Settings
    from app.tasks.intrusion.task import IntrusionTask
    return Settings, IntrusionTask


def camera_policy(cfg, row=None):
    from .common import p
    import json
    production = cfg.get("production", {})
    if "policy" not in production:
        raise ValueError("Explicit production.policy required; do not infer deployed defaults from fsm")
    options = dict(production["policy"])
    if row and row.get("camera_config_file") and not str(row["camera_config_file"]) == "nan":
        exported = json.loads(p(cfg, row["camera_config_file"]).read_text(encoding="utf-8"))
        options.update(exported["intrusion_config"])
    return options


def baseline_label(cfg,rows):
    """C2_default is reserved for policy AND camera exports tied to this SHA."""
    if cfg.get('production',{}).get('baseline_origin')!='CAMERA_EXPORT':return 'DEV_DECLARED'
    import json
    from .common import p
    from .provenance import git,repo_root
    commit=git(repo_root(cfg),'rev-parse','HEAD')
    for row in rows:
        if not row.get('camera_config_file'):raise ValueError('C2_default requires an exported camera config for every video')
        export=json.loads(p(cfg,row['camera_config_file']).read_text(encoding='utf-8'))
        if export.get('repo_sha')!=commit or export.get('camera_id')!=row['camera_id'] or export.get('origin')!='READ_ONLY_CAMERA_EXPORT':
            raise ValueError('C2_default export SHA/camera provenance mismatch')
        if not export.get('source_mapping_verified'):raise ValueError('C2_default requires verified camera-to-video mapping')
    return 'C2_default'


def settings_for(cfg):
    from .common import p
    Settings, _ = modules(cfg)
    settings = Settings.from_env()
    # Recorded explicit settings win over ambient process environment.
    for key, value in cfg["production"].get("settings", {}).items():
        if not hasattr(settings, key):
            raise ValueError(f"Unknown production setting {key}")
        setattr(settings, key, value)
    settings.intrusion_explicit_fields = tuple(cfg["production"].get("explicit_thresholds", ()))
    for key in ("person_model", "pose_model"):
        if key in cfg["production"]:
            path = p(cfg, cfg["production"][key]).resolve()
            setattr(settings, key+"_path", path)
            setattr(settings, key.replace("_model", "_engine")+"_path", path.with_suffix(".engine"))
    return settings


class PacketSession:
    def __init__(self, names):
        self.model = SimpleNamespace(names={int(k):v for k,v in names.items()})
        self.result = None
        self.last_diagnostics = {}

    def track(self, *_args, **_kwargs):
        return self.result

    def set(self, packet):
        records = packet["tracked"]
        self.result = SimpleNamespace(boxes=SimpleNamespace(
            xyxy=np.asarray([d["box"] for d in records]).reshape(-1,4),
            id=np.asarray([d["track_id"] for d in records]),
            conf=np.asarray([d["confidence"] for d in records]),
            cls=np.asarray([d["class_id"] for d in records])), keypoints=None)
        if records and any("keypoints" in d for d in records):
            self.result.keypoints = SimpleNamespace(data=np.asarray([d.get("keypoints", [[0,0,0]]*17) for d in records]))
        self.last_diagnostics = packet.get("yolo_diagnostics", {})


class ProductionAdapter:
    def __init__(self, cfg, roi, width, height, names, row=None):
        settings = settings_for(cfg)
        _, Task = modules(cfg)
        self.session = PacketSession(names)
        registry = SimpleNamespace(new_pose_session=lambda:self.session, new_detection_session=lambda:self.session,
                                   yolo_predict_kwargs=lambda:{})
        provider = SimpleNamespace(current=lambda:roi, describe=lambda:{"source":"benchmark_explicit_roi"})
        self.task = Task(registry, settings, logging.getLogger("mai-bench"), provider)
        self.task.configure(camera_policy(cfg, row))
        self.task.load()
        self.frame = np.zeros((height,width,3), np.uint8)
        self.last_time = None

    @property
    def effective_config(self):
        return asdict(self.task.config)

    def process(self, packet):
        if packet.get("stale", False) or packet.get("skipped", False):
            return None  # Live worker does not advance its task on these samples.
        now = float(packet["fsm_observed_ms"])
        if not math.isfinite(now):raise ValueError('Non-finite FSM observation timestamp')
        if self.last_time is not None and now < self.last_time:
            raise ValueError("Non-monotonic FSM observation timestamps")
        self.last_time = now
        self.session.set(packet)
        return self.task.process(self.frame, {"observed_at_ms": now})
