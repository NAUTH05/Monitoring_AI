"""Chạy lại video đã ghi qua YOLO + ByteTrack, ĐÚNG điều kiện vận hành:
- lấy mẫu khung theo tốc độ f dựa trên dấu thời gian VIDEO (không phải mọi khung);
- cùng mô hình, ngưỡng tin cậy, tracker như AI-Cam.

Kết quả: detections/<video>.jsonl.gz
  dòng 1: {"meta": {...}}
  mỗi dòng sau: {"k": chỉ số khung xử lý, "t": giây (video), "ti": ms suy luận,
                 "tr": [[track_id, x1, y1, x2, y2, conf], ...]}
Các luật C0–C5 sau đó tính lại từ tệp này, không cần chạy lại mô hình.
"""
from __future__ import annotations

import gzip
import json
import time
from pathlib import Path

import cv2

from .common import det_path, p, videos


def replay_video(cfg: dict, video_path: Path, out_path: Path, model) -> dict:
    r = cfg["replay"]
    f = float(cfg["fsm"]["f"])
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise SystemExit(f"Không mở được video: {video_path}")
    fps_src = cap.get(cv2.CAP_PROP_FPS) or 0.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    meta = {"video": video_path.name, "fps_src": fps_src, "f": f, "w": w, "h": h,
            "model": str(r["model"]), "conf": cfg["fsm"]["person_conf"], "tracker": r.get("tracker", "bytetrack.yaml"),
            "imgsz": r.get("imgsz"), "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:  # reset trạng thái tracker giữa các video
        model.predictor = None
    except Exception:
        pass
    kwargs = {"persist": True, "tracker": meta["tracker"], "conf": float(cfg["fsm"]["person_conf"]),
              "classes": [int(r.get("person_class", 0))], "verbose": False}
    if r.get("device") is not None:
        kwargs["device"] = r["device"]
    if r.get("imgsz"):
        kwargs["imgsz"] = int(r["imgsz"])
    if r.get("half"):
        kwargs["half"] = True

    n_in = n_proc = 0
    next_ms = 0.0
    step = 1000.0 / f
    tmp = out_path.with_name(out_path.name + ".part")   # chỉ đổi tên khi chạy xong → không để lại tệp dở
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"meta": meta}) + "\n")
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            n_in += 1
            t_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            if fps_src > 0 and t_ms <= 0 and n_in > 1:  # một số container không trả POS_MSEC
                t_ms = (n_in - 1) * 1000.0 / fps_src
            if t_ms + 1e-6 < next_ms:
                continue
            next_ms += step
            while next_ms <= t_ms:  # bù khi video có khoảng trống
                next_ms += step
            t0 = time.perf_counter()
            res = model.track(frame, **kwargs)[0]
            ti = (time.perf_counter() - t0) * 1000.0
            tr = []
            if res.boxes is not None and res.boxes.id is not None:
                for b, i, c in zip(res.boxes.xyxy.cpu().tolist(), res.boxes.id.int().cpu().tolist(),
                                   res.boxes.conf.cpu().tolist()):
                    tr.append([int(i), round(b[0], 1), round(b[1], 1), round(b[2], 1), round(b[3], 1), round(c, 3)])
            fh.write(json.dumps({"k": n_proc, "t": round(t_ms / 1000.0, 4), "ti": round(ti, 2), "tr": tr}) + "\n")
            n_proc += 1
    cap.release()
    tmp.replace(out_path)
    return {"video": video_path.name, "frames_in": n_in, "frames_processed": n_proc}


def run(cfg: dict, only: list | None = None, force: bool = False) -> None:
    from ultralytics import YOLO  # chỉ cần khi replay

    r = cfg["replay"]
    vids = videos(cfg)
    if only:
        vids = vids[vids.video.isin(only)]
    vdir = p(cfg, cfg["data"]["videos_dir"])
    for _, row in vids.iterrows():
        out = det_path(cfg, row.video)
        if out.exists() and not force:
            print(f"[bỏ qua] {row.video} đã có {out.name}")
            continue
        model = YOLO(str(p(cfg, r["model"])), task="detect")  # tracker mới cho mỗi video
        info = replay_video(cfg, vdir / row.video, out, model)
        print(f"[replay] {info['video']}: {info['frames_processed']} khung xử lý / {info['frames_in']} khung gốc")
