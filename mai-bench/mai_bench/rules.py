"""Áp các cấu hình C0–C5 lên log phát hiện (detections) để sinh cảnh báo.

C0  mỗi track_id mới = 1 cảnh báo, bỏ qua ROI
C1  ROI theo khung: N = 1, T_d = 0 (chỉ còn chống lặp)
C2  FSM lịch sử của bản thảo 4b (không phải baseline dev)
C3  C2 nhưng đặt lại t0 khi trượt ở ENTERING
C4  C2 với tiêu chí điểm chân thay cho O(B,R)
C5  C2 với tiêu chí lai: O >= τ và (điểm chân ∈ R hoặc hộp chạm mép dưới ảnh)

Kết quả:
  alerts/<cfg>.csv  : video,config,t_alert_s,track_id
  flags/<video>.parquet|csv.gz : video,k,t,track_id,ov,s_overlap,s_foot (cho ước lượng a, b, σ)
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd

from .common import CONFIGS, det_path, fsm_params, out_dir, p, read_jsonl_gz, videos
from .fsm import Roi, Tracker, load_roi_json, repo_tracker


def _inside(cfg_name: str, roi: Roi, box, tau: float) -> bool:
    if cfg_name == "C4":
        return roi.foot_inside(box)
    ov = roi.overlap(box)
    if cfg_name == "C5":
        return ov >= tau and (roi.foot_inside(box) or roi.touches_bottom(box))
    return ov >= tau


def alerts_for_video(cfg: dict, video: str, roi_file: str, cfg_name: str, repo: Optional[str] = None,
                     **override) -> list:
    path = det_path(cfg, video)
    it = read_jsonl_gz(path)
    meta = next(it)["meta"]
    roi = Roi(load_roi_json(str(p(cfg, roi_file))), meta["w"], meta["h"])
    prm = fsm_params(cfg, **override)
    if cfg_name == "C1":
        prm.min_inside_frames, prm.intrusion_dwell_ms = 1, 0
    if cfg_name == "C3":
        prm.reset_dwell_on_miss = True
    # Historical C0-C5 retain manuscript-4b behavior, regardless of --repo.
    tracker = Tracker(prm)
    out, seen = [], set()
    for fr in it:
        if fr.get('stale') or fr.get('skipped'):continue
        if cfg_name == "C0":
            for tid, *_ in fr["tr"]:
                if tid not in seen:
                    seen.add(tid); out.append((video, cfg_name, fr["t"], tid))
            continue
        obs = {}
        for tid, x1, y1, x2, y2, _c in fr["tr"]:
            c = roi.clamp((x1, y1, x2, y2))
            if c is None:
                continue
            obs[int(tid)] = _inside(cfg_name, roi, c, prm.overlap_threshold)
        for tid in tracker.tick(fr["k"] + 1, fr.get('fsm_observed_ms',fr['t']*1000.), obs):
            out.append((video, cfg_name, fr["t"], tid))
    return out


def production_alerts(cfg, video, row):
    from .production import ProductionAdapter
    from .provenance import verify_cache
    verify_cache(cfg,row)
    it=read_jsonl_gz(det_path(cfg,video)); meta=next(it)["meta"]
    if meta.get("schema_version") != 2:
        raise ValueError("Deployed replay needs v2 classes/keypoints/timestamps; old bbox caches are insufficient")
    adapter=ProductionAdapter(cfg,load_roi_json(str(p(cfg,row["roi_file"]))),meta["w"],meta["h"],meta["class_names"],row)
    if adapter.effective_config != meta["effective_config"]:
        raise ValueError("Policy changed after inference; create another replay run")
    output=[]
    for packet in it:
        decision=adapter.process(packet)
        if 'production_result' in packet and decision!=packet['production_result']:
            raise ValueError('Full task decisions differ from cached native replay output')
        if decision is not None:
            for det in decision["new_violations"]:
                output.append((video,"DEV_DECLARED",packet["t"],det["trackId"]))
    return output


def flags_for_video(cfg: dict, video: str, roi_file: str) -> pd.DataFrame:
    it = read_jsonl_gz(det_path(cfg, video))
    meta = next(it)["meta"]
    roi = Roi(load_roi_json(str(p(cfg, roi_file))), meta["w"], meta["h"])
    tau = cfg["fsm"]["tau"]
    rows = []
    for fr in it:
        if fr.get('stale') or fr.get('skipped'):continue
        for tid, x1, y1, x2, y2, _c in fr["tr"]:
            c = roi.clamp((x1, y1, x2, y2))
            if c is None:
                continue
            ov = roi.overlap(c)
            rows.append((video, fr["k"], fr["t"], int(tid), round(ov, 4), ov >= tau, roi.foot_inside(c)))
    return pd.DataFrame(rows, columns=["video", "k", "t", "track_id", "ov", "s_overlap", "s_foot"])


def run(cfg: dict, repo: Optional[str] = None, configs=None) -> None:
    from .provenance import write_manifest,verify_cache
    write_manifest(cfg,"rules")
    configs = configs or CONFIGS
    vids = videos(cfg)
    for row in vids.to_dict('records'):verify_cache(cfg,row)
    adir = out_dir(cfg, "alerts"); fdir = out_dir(cfg, "flags")
    for c in configs:
        rows = []
        for _, v in vids.iterrows():
            if not det_path(cfg, v.video).exists():
                raise FileNotFoundError(f'Missing detections for {v.video}; replay before rule evaluation')
            rows += alerts_for_video(cfg, v.video, v.roi_file, c, repo=repo)
        pd.DataFrame(rows, columns=["video", "config", "t_alert_s", "track_id"]).to_csv(adir / f"{c}.csv", index=False)
        print(f"[rules] {c}: {len(rows)} cảnh báo")
    if cfg.get("production",{}).get("policy") is not None:
        deployed=[]
        for row in vids.to_dict("records"):
            deployed+=production_alerts(cfg,row["video"],row)
        pd.DataFrame(deployed,columns=["video","config","t_alert_s","track_id"]).to_csv(adir/"DEV_DECLARED.csv",index=False)
    for _, v in vids.iterrows():
        if det_path(cfg, v.video).exists():
            flags_for_video(cfg, v.video, v.roi_file).to_csv(fdir / (Path(v.video).stem + ".csv.gz"), index=False)
