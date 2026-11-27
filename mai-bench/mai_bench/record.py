"""Ghi video từ camera (RTSP/webcam) kèm dấu thời gian THỰC của từng khung.

python -m mai_bench record --src rtsp://... --out data/videos/cam01_P01.mp4 --minutes 30

Tạo cam01_P01.mp4 và cam01_P01.frames.csv (k,t_video_s,t_wall_epoch). Tệp frames.csv cho phép
đổi thời điểm gán nhãn (giây video) sang giờ thực để đo độ trễ đầu – cuối khi chạy thật.
Nên chạy trên cùng máy AI-Cam hoặc máy đã đồng bộ NTP.
"""
from __future__ import annotations

import csv
import time
from pathlib import Path

import cv2


def run(src: str, out: str, minutes: float, fps: float | None = None) -> None:
    cap = cv2.VideoCapture(int(src) if src.isdigit() else src)
    if not cap.isOpened():
        raise SystemExit(f"Không mở được nguồn {src}")
    src_fps = fps or cap.get(cv2.CAP_PROP_FPS) or 25.0
    ok, frame = cap.read()
    if not ok:
        raise SystemExit("Không đọc được khung đầu tiên")
    h, w = frame.shape[:2]
    outp = Path(out); outp.parent.mkdir(parents=True, exist_ok=True)
    vw = cv2.VideoWriter(str(outp), cv2.VideoWriter_fourcc(*"mp4v"), src_fps, (w, h))
    fcsv = outp.with_suffix(".frames.csv")
    t_end = time.time() + minutes * 60
    k = 0
    with open(fcsv, "w", newline="") as fh:
        wr = csv.writer(fh); wr.writerow(["k", "t_video_s", "t_wall_epoch"])
        while ok and time.time() < t_end:
            tw = time.time()
            vw.write(frame)
            wr.writerow([k, round(k / src_fps, 4), round(tw, 4)])
            k += 1
            ok, frame = cap.read()
    vw.release(); cap.release()
    print(f"[record] {k} khung → {outp} và {fcsv.name}")
