"""Versioned tracking cache. Fixed offline cadence is not a live FPS claim."""
from __future__ import annotations

import gzip
import json
import logging
import time

import cv2
import pandas as pd

from .common import det_path, p, videos
from .production import ProductionAdapter, camera_policy, settings_for, modules
from .provenance import sha256, write_manifest, replay_fingerprint


def tracked_packet(result):
    records = []
    if result.boxes is not None and result.boxes.id is not None:
        boxes = result.boxes
        poses = result.keypoints.data.tolist() if getattr(result, "keypoints", None) is not None else None
        for index, (box, tid, conf, cls) in enumerate(zip(boxes.xyxy.tolist(), boxes.id.tolist(), boxes.conf.tolist(), boxes.cls.tolist())):
            row = {"track_id":int(tid), "box":box, "confidence":float(conf), "class_id":int(cls)}
            if poses is not None: row["keypoints"] = poses[index]
            records.append(row)
    return records


def run(cfg, only=None, force=False):
    from .check import validate
    validate(cfg)
    import random
    import numpy as np
    import torch
    seed=int(cfg.get('eval',{}).get('seed',2026))
    random.seed(seed);np.random.seed(seed);torch.manual_seed(seed)
    modules(cfg)
    from app.core.model_registry import ModelRegistry
    from app.tasks.intrusion.state import IntrusionConfig
    from .fsm import load_roi_json
    settings = settings_for(cfg)
    registry = ModelRegistry(settings, logging.getLogger("mai-bench"))
    registry.load([])
    mode = cfg.get("replay", {}).get("mode", "fixed_cadence_offline")
    if mode not in {"fixed_cadence_offline", "observed_cadence"}: raise ValueError("Unknown replay cadence mode")
    provenance = write_manifest(cfg,"replay",{"cadence_mode":mode,"timing_scope":"offline task processing, no live performance claim"})
    selected = videos(cfg)
    if only:
        selected = selected[selected.video.isin(only)]
        if set(only) != set(selected.video): raise ValueError("Unknown requested video")
    for row in selected.to_dict("records"):
        video, target = row["video"], det_path(cfg,row["video"])
        if target.exists() and not force: raise FileExistsError(f"Replay exists: {target}; choose another run or explicitly --force")
        cap = cv2.VideoCapture(str(p(cfg,cfg["data"]["videos_dir"])/video))
        if not cap.isOpened(): raise ValueError(f"Cannot decode {video}")
        source_fps = float(cap.get(cv2.CAP_PROP_FPS))
        width,height = int(cap.get(3)),int(cap.get(4))
        roi = load_roi_json(str(p(cfg,row["roi_file"])))
        policy = camera_policy(cfg,row)
        config = IntrusionConfig.for_camera(settings,policy)
        session = registry.new_pose_session() if config.spatial_mode == "pose" else registry.new_detection_session()
        names = registry._read_names(session.model)
        keep = [k for k,v in names.items() if v.lower() == "person" or (config.rider_aware and v.lower() in {"bicycle","motorcycle"})]
        if not any(names[k].lower() == "person" for k in keep): raise ValueError("Checkpoint has no person class")
        adapter = ProductionAdapter(cfg,roi,width,height,names,row)
        fps = float(policy.get("processingFps",settings.processing_fps))
        cadence = None
        if mode == "observed_cadence":
            cadence = pd.read_csv(p(cfg,row["cadence_csv"]))
            required = {"source_frame_index","t_video_s","capture_monotonic_s","processing_started_epoch_s","source_sequence","stale"}
            if not required <= set(cadence): raise ValueError(f"Observed cadence requires {sorted(required)}")
            if cadence.source_frame_index.duplicated().any() or not cadence.capture_monotonic_s.is_monotonic_increasing:
                raise ValueError("Duplicate frame mapping or reversed acquisition clock")
            for field in ('t_video_s','capture_monotonic_s','processing_started_epoch_s','source_frame_index','source_sequence'):
                values=cadence[field].to_numpy(float)
                if not np.isfinite(values).all() or (np.diff(values)<=0).any():raise ValueError('Observed cadence requires finite, strictly increasing '+field)
            if not cadence.stale.astype(str).str.lower().isin(['true','false','1','0']).all():raise ValueError('Invalid stale flag')
        source = str(registry.pose_source if config.spatial_mode == 'pose' else registry.person_source)
        meta = {"schema_version":2,"video":video,"camera_id":row["camera_id"],"w":width,"h":height,
                "fps_src":source_fps,"f":fps,"mode":mode,"class_names":names,"effective_config":adapter.effective_config,
                "model":source,"checkpoint_sha256":sha256(source),"manifest_id":provenance["manifest_id"],
                "input_fingerprint":replay_fingerprint(cfg,row),"configured_checkpoints":provenance['model_checkpoints'],
                "policy":policy,"data_kind":cfg["project"].get("data_kind","UNVERIFIED"),
                "duration_s":min(float(cap.get(cv2.CAP_PROP_FRAME_COUNT))/source_fps,float(cfg.get('replay',{}).get('max_seconds',float('inf')))) if source_fps>0 else None}
        tmp = target.with_name(target.name+".part")
        next_t=0.; index=-1; processed=0; last_pts=-1.
        requests = iter(cadence.to_dict("records")) if cadence is not None else None
        end_s = cfg.get("replay",{}).get("max_seconds")
        try:
            with gzip.open(tmp,"wt",encoding="utf-8") as handle:
                handle.write(json.dumps({"meta":meta})+"\n")
                while True:
                    mapped = next(requests,None) if requests is not None else None
                    if requests is not None and mapped is None: break
                    if mapped is not None: cap.set(cv2.CAP_PROP_POS_FRAMES,int(mapped["source_frame_index"]))
                    ok,frame = cap.read()
                    if not ok: break
                    index = int(mapped["source_frame_index"]) if mapped else index+1
                    pts = float(mapped["t_video_s"]) if mapped else cap.get(cv2.CAP_PROP_POS_MSEC)/1000.
                    if pts <= last_pts:
                        if source_fps <= 0: raise ValueError("No monotonic PTS or FPS fallback")
                        pts=index/source_fps
                    last_pts=pts
                    if end_s is not None and pts >= float(end_s): break
                    if mapped is None and pts+1e-8 < next_t: continue
                    if mapped is None:
                        next_t+=1/fps
                        while next_t <= pts: next_t+=1/fps
                    packet={"k":processed,"t":pts,"source_frame_index":index,
                            "source_sequence":int(mapped["source_sequence"]) if mapped else index+1,
                            "capture_epoch_s":mapped.get('capture_epoch_s') if mapped else None,"capture_monotonic_s":float(mapped["capture_monotonic_s"]) if mapped else None,
                            "fsm_observed_ms":float(mapped["capture_monotonic_s"])*1000 if mapped else pts*1000,
                            "stale":str(mapped["stale"]).lower() in {"true","1"} if mapped else False,
                            "processing_started_epoch_s":time.time(),"tracked":[]}
                    before=time.perf_counter()
                    if not packet["stale"]:
                        detection=session.track(frame,conf=config.person_conf,classes=keep,**registry.yolo_predict_kwargs())
                        packet["tracked"]=tracked_packet(detection)
                    packet["ti"]=(time.perf_counter()-before)*1000
                    packet["processing_ended_epoch_s"]=time.time()
                    packet["observed_processing_started_epoch_s"]=mapped["processing_started_epoch_s"] if mapped else None
                    packet["yolo_diagnostics"]=session.last_diagnostics
                    packet["production_result"]=adapter.process(packet)
                    packet["tr"]=[[d["track_id"],*d["box"],d["confidence"]] for d in packet["tracked"] if names[d["class_id"]].lower()=="person"]
                    handle.write(json.dumps(packet)+"\n")
                    if not packet["stale"]: processed+=1
        finally: cap.release()
        tmp.replace(target)
        print(f"[replay] {video}: {processed} observations, {mode}; not measured live FPS")
