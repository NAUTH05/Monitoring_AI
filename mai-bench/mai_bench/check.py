"""Fail closed on drift, ambiguous data or incomplete compatibility tests."""
import json
import math

import pandas as pd

from .common import labels,negatives,p,videos
from .provenance import repo_root,source_hashes,write_manifest,benchmark_hashes,sha256
from .production import camera_policy,settings_for


def validate(cfg,require_receipt=True):
    root=repo_root(cfg)
    kind=cfg["project"].get("data_kind")
    if kind not in {"SYNTHETIC","EMPIRICAL","UNLABELLED"}:raise ValueError("Explicit project.data_kind required")
    table=videos(cfg)
    if table.video.duplicated().any():raise ValueError("Duplicate video identifiers")
    if not set(table.split)<={"train","val","test","exploratory"}:raise ValueError("Unknown split")
    if (table.groupby("phien").split.nunique()>1).any():raise ValueError("Session leakage across splits")
    if table[['video','phien','split','camera_id','roi_file']].isna().any().any():raise ValueError('Missing dataset identity')
    content_splits={}; durations={}
    for row in table.to_dict("records"):
        if not (p(cfg,cfg["data"]["videos_dir"])/row["video"]).is_file():raise ValueError("Missing video "+row["video"])
        from .fsm import load_roi_json
        load_roi_json(str(p(cfg,row["roi_file"])))
        fps=float(camera_policy(cfg,row).get("processingFps",settings_for(cfg).processing_fps))
        if not math.isfinite(fps) or not .1<=fps<=30:raise ValueError("Invalid processing FPS")
        if kind=="EMPIRICAL" and str(row.get("annotations_complete","")).lower()!="true":
            raise ValueError("Scientific metrics require complete adjudicated annotations, including negative-only videos")
        if kind!='SYNTHETIC':
            file=p(cfg,cfg['data']['videos_dir'])/row['video']
            digest=sha256(file)
            if digest in content_splits and content_splits[digest]!=row['split']:
                raise ValueError('Identical video content leakage across splits')
            content_splits[digest]=row['split']
            import cv2
            capture=cv2.VideoCapture(str(file))
            rate=capture.get(cv2.CAP_PROP_FPS); frames=capture.get(cv2.CAP_PROP_FRAME_COUNT)
            readable=capture.isOpened();capture.release()
            if not readable or not math.isfinite(rate) or rate<=0 or frames<=0:raise ValueError('Undecodable video or missing duration')
            durations[row['video']]=frames/rate
    L=labels(cfg)
    if L.duplicated(["video","event_id"]).any():raise ValueError("Duplicate ground-truth episode IDs")
    if L.split.isna().any():raise ValueError("Labels reference unknown video")
    if (L.t_end_s<=L.t_start_s).any() or (L.t_start_s<0).any():raise ValueError("Invalid ground-truth intervals")
    if not all(math.isfinite(float(x)) for x in L[["t_start_s","t_end_s"]].to_numpy().flat):raise ValueError("Invalid label times")
    N=negatives(cfg)
    for intervals in (L,N):
        if not set(intervals.video)<=set(table.video):raise ValueError('Intervals reference unknown video')
        if intervals.duplicated(['video','t_start_s','t_end_s']).any():raise ValueError('Duplicate interval records')
        for r in intervals.itertuples():
            if not all(math.isfinite(float(x)) for x in (r.t_start_s,r.t_end_s)) or not 0<=r.t_start_s<r.t_end_s:
                raise ValueError('Invalid annotation interval')
            if r.video in durations and r.t_end_s>durations[r.video]+1e-6:raise ValueError('Annotation exceeds video duration')
    for r in N.itertuples():
        overlap=L[(L.video==r.video)&(L.t_start_s<r.t_end_s)&(L.t_end_s>r.t_start_s)]
        other=N[(N.video==r.video)&(N.t_start_s<r.t_end_s)&(N.t_end_s>r.t_start_s)]
        if len(overlap) or len(other)>1:raise ValueError('Negative intervals overlap events or each other')
    if require_receipt:
        receipt=p(cfg,cfg.get("compatibility",{}).get("receipt","compatibility.json"))
        if not receipt.is_file():raise ValueError("Run pytest tests -q first; compatibility receipt missing")
        result=json.loads(receipt.read_text())
        if result.get("status")!="PASS" or result.get("skipped",1) or result.get("failed",1):raise ValueError("Compatibility tests did not all pass without skips")
        if result.get("source_hashes")!=source_hashes(root):raise ValueError("Source changed after compatibility tests; rerun pytest")
        if result.get('benchmark_hashes')!=benchmark_hashes():raise ValueError('Benchmark/tests changed after compatibility tests; rerun pytest')
    return {"status":"PASS","data_kind":kind,"video_count":len(table),"label_count":len(L),
            "baseline_origin":cfg.get("production",{}).get("baseline_origin","DECLARED_NOT_OBSERVED")}


def run(cfg):
    try:
        result=validate(cfg)
        write_manifest(cfg,"check",{"validation":result})
        print(json.dumps(result));return 0
    except (ValueError,OSError,KeyError) as exc:
        print(f"[check FAIL] {exc}");return 1
