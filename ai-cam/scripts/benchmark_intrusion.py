"""Offline, read-only video replay. Never connects to Event/DB/storage APIs.

Replay uses source timestamps, one shared registry and independent trackers.
--pace measures achieved FPS under the requested wall-clock schedule. Without
it throughput is offline processing speed, not live achieved FPS. A test ROI
is required and never changes the camera's saved polygon.
"""
from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.core.model_registry import ModelRegistry
from app.tasks.intrusion.task import IntrusionTask


def historical_task(ref):
    root = Path(__file__).resolve().parents[2]
    for source, name in (("state", "_baseline_state"), ("task", "_baseline_task")):
        text = subprocess.check_output(["git", "show", f"{ref}:ai-cam/app/tasks/intrusion/{source}.py"], cwd=root, text=True)
        text = text.replace("from .state import", "from ._baseline_state import")
        module = types.ModuleType(f"app.tasks.intrusion.{name}")
        module.__package__ = "app.tasks.intrusion"
        sys.modules[module.__name__] = module
        exec(compile(text, f"{ref}/{source}.py", "exec"), module.__dict__)
    return module.IntrusionTask


def event_metrics(predictions, labels, duration_s):
    """One-to-one event matching by camera AND source time, independent of IDs."""
    remaining = set(range(len(labels)))
    matched = []
    fp = 0
    duplicates = 0
    for p in sorted(predictions, key=lambda p: p["time_s"]):
        candidates = [i for i in remaining if labels[i]["camera"] == p["camera"]
                      and labels[i]["start_s"] <= p["time_s"] <= labels[i]["end_s"]]
        if candidates:
            i = min(candidates, key=lambda i: labels[i]["start_s"])
            remaining.remove(i)
            matched.append((i, p["time_s"]-labels[i]["start_s"]))
        else:
            fp += 1
            duplicates += any(g["camera"] == p["camera"] and g["start_s"] <= p["time_s"] <= g["end_s"] for g in labels)
    tp, fn = len(matched), len(remaining)
    precision = tp/(tp+fp) if tp+fp else None
    recall = tp/len(labels) if labels else None
    groups = {}
    for group in {g["category"] for g in labels}:
        ids = {i for i, g in enumerate(labels) if g["category"] == group}
        hits = sum(i in ids for i, _ in matched)
        groups[group] = {"ground_truth": len(ids), "true_positives": hits, "recall": hits/len(ids)}
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall,
            "f1": 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,
            "false_alerts_per_hour": fp*3600/duration_s if duration_s else None,
            "duplicate_events": duplicates,
            "event_latency_ms": [round(dt*1000, 2) for _, dt in matched], "categories": groups}


def replay(paths, registry, task_class, roi, fps, seconds, offset, pace, legacy, previews=None):
    log = logging.getLogger("replay")
    sessions = []
    for path in paths:
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            raise ValueError(f"Cannot open {path}")
        source_fps = cap.get(cv2.CAP_PROP_FPS)
        if source_fps <= 0:
            raise ValueError(f"Missing source FPS: {path}")
        cap.set(cv2.CAP_PROP_POS_MSEC, offset*1000)
        task = task_class(registry, registry.settings, log, SimpleNamespace(current=lambda: roi, describe=lambda: {}))
        if not legacy:
            task.configure({"sensitivityProfile": "HIGH", "riderAware": True})
        task.load()
        sessions.append({"cap": cap, "task": task, "source_fps": source_fps, "frame": None,
                         "index": -1, "count": 0, "latencies": [], "read_ms": [], "events": [],
                         "people": 0, "riders": 0, "roi_candidates": 0, "rejected": 0, "late": 0})
    # Warm up shared predictors before measuring steady-state replay.
    for s in sessions:
        ok, frame = s["cap"].read()
        if ok:
            model = s["task"]._pose_session.model
            for _ in range(3):
                model.predict(frame, conf=.35, **registry.yolo_predict_kwargs())
        s["cap"].set(cv2.CAP_PROP_POS_MSEC, offset*1000)
    started = time.perf_counter()
    for step in range(round(seconds*fps)):
        deadline = started + step/fps
        if pace:
            time.sleep(max(0., deadline-time.perf_counter()))
        for index, s in enumerate(sessions):
            target_index = round(step*s["source_fps"]/fps)
            read_start = time.perf_counter()
            while s["index"] < target_index:
                if not s["cap"].grab():
                    raise ValueError("Clip ended before requested evaluation window")
                s["index"] += 1
            ok, frame = s["cap"].retrieve()
            if not ok:
                raise ValueError("Decode failed")
            s["read_ms"].append((time.perf_counter()-read_start)*1000)
            t = offset+target_index/s["source_fps"]
            before = time.perf_counter()
            if legacy:
                # The pinned task uses time.time for dwell; replay the clip clock.
                import app.tasks.intrusion._baseline_task as baseline_module
                baseline_module.time = SimpleNamespace(time=lambda: t)
            result = s["task"].process(frame, {"observed_at_ms": t*1000})
            s["latencies"].append((time.perf_counter()-before)*1000)
            s["late"] += pace and time.perf_counter() > deadline+1/fps
            s["count"] += 1
            s["people"] += result["count"]
            d = result.get("diagnostics", {})
            s["riders"] += d.get("rider_associations", 0)
            s["roi_candidates"] += d.get("roi_candidates", 0)
            s["rejected"] += d.get("rejected_candidates", 0)
            for det in result["new_violations"]:
                s["events"].append({"camera": str(paths[index]), "time_s": t,
                                    "subtype": det.get("detectionSubtype", "PERSON"), "track_id": det["trackId"]})
            if previews and result["new_violations"]:
                previews.mkdir(parents=True, exist_ok=True)
                preview = previews / f"{'baseline' if legacy else 'high'}_{fps:g}_{index}_{step}.jpg"
                if not preview.exists():
                    cv2.imwrite(str(preview), s["task"].annotate(frame, result))
    if pace:
        time.sleep(max(0., started+seconds-time.perf_counter()))
    elapsed = time.perf_counter()-started
    outputs = []
    for path, s in zip(paths, sessions):
        s["cap"].release()
        outputs.append({"camera": str(path), "source_fps": s["source_fps"], "processed": s["count"],
                        "actual_fps": s["count"]/elapsed, "latency_p50_ms": float(np.percentile(s["latencies"], 50)),
                        "latency_p95_ms": float(np.percentile(s["latencies"], 95)),
                        "decode_p95_ms": float(np.percentile(s["read_ms"], 95)), "late_frames": s["late"],
                        "tracked_person_observations": s["people"], "rider_association_observations": s["riders"],
                        "roi_candidates": s["roi_candidates"], "rejected_candidates": s["rejected"], "events": s["events"]})
    return {"policy": "baseline" if legacy else "HIGH+rider", "target_fps": fps, "paced": pace,
            "elapsed_s": elapsed, "source_seconds": seconds, "offset_s": offset,
            "models": registry.describe(), "cameras": outputs}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("videos", nargs="+", type=Path)
    p.add_argument("--roi", required=True, help="JSON normalized polygon or file")
    p.add_argument("--rates", default="5,8,10,12,15")
    p.add_argument("--seconds", type=float, default=10)
    p.add_argument("--offset", type=float, default=0)
    p.add_argument("--pace", action="store_true")
    p.add_argument("--baseline-ref")
    p.add_argument("--labels", type=Path, help="JSON list: camera,start_s,end_s,category")
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--previews", type=Path, help="Optional annotated event frames for visual review")
    a = p.parse_args()
    if a.output.exists():
        p.error("Output exists; choose a new output path")
    roi = json.loads(a.roi if a.roi.lstrip().startswith("[") else Path(a.roi).read_text())
    rates = [float(f) for f in a.rates.split(",")]
    if not all(.1 <= f <= 30 for f in rates) or a.seconds <= 0:
        p.error("Rates must be .1..30 and seconds positive")
    settings = Settings.from_env()  # Does not load .env or call backend.
    registry = ModelRegistry(settings, logging.getLogger("benchmark"))
    registry.load([])
    runs = []
    labels = json.loads(a.labels.read_text()) if a.labels else None
    if a.baseline_ref:
        runs.append(replay(a.videos, registry, historical_task(a.baseline_ref), roi, 5., a.seconds, a.offset, a.pace, True, a.previews))
        print(json.dumps({"policy": runs[-1]["policy"], "target": 5, "fps": [c["actual_fps"] for c in runs[-1]["cameras"]]}), flush=True)
    for fps in rates:
        runs.append(replay(a.videos, registry, IntrusionTask, roi, fps, a.seconds, a.offset, a.pace, False, a.previews))
        print(json.dumps({"policy": runs[-1]["policy"], "target": fps, "fps": [c["actual_fps"] for c in runs[-1]["cameras"]]}), flush=True)
    for run in runs:
        selected = None if labels is None else [g for g in labels if g["camera"] in {str(v) for v in a.videos}
                                                and a.offset <= g["start_s"] < a.offset+a.seconds]
        run["accuracy"] = (event_metrics([e for c in run["cameras"] for e in c["events"]], selected, a.seconds*len(a.videos))
                           if selected is not None else {"status": "pending_ground_truth_labels"})
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps({"runs": runs}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
