"""Công cụ gán nhãn sự kiện xâm nhập trên video (OpenCV, không cần cài thêm).

python -m mai_bench label -c config.yaml --video cam01_P01.mp4 [--annotator A]

Phím:
  Space   phát / dừng            a / d   lùi / tiến 1 khung (khi dừng)
  j / l   lùi / tiến 5 giây      [ / ]   giảm / tăng tốc độ phát
  1 2 3   chọn tầng: 1=chan_ro  2=chan_che  3=di_ngang_truoc (dùng cho đoạn âm tính)
  s       đánh dấu BẮT ĐẦU xâm nhập     e   đánh dấu KẾT THÚC → lưu sự kiện
  m       đổi số người của sự kiện đang đánh dấu (1 ↔ 2+)
  n       bắt đầu / kết thúc đoạn ÂM TÍNH (đi ngang phía trước ROI, không xâm nhập)
  u       xoá sự kiện vừa lưu           q   lưu và thoát
Quy ước: "trong ROI" = vị trí đứng thực tế nằm trong vạch băng dính trên sàn.
Ghi vào labels.csv / negatives.csv (nối thêm). Hai người gán nhãn dùng --annotator khác nhau
để tính κ (tệp labels_<annotator>.csv).
"""
from __future__ import annotations

import csv
from pathlib import Path

import cv2
import numpy as np

from .common import p, videos
from .fsm import load_roi_json

TANG = {ord("1"): "chan_ro", ord("2"): "chan_che", ord("3"): "di_ngang_truoc"}


def run(cfg: dict, video: str, annotator: str | None = None) -> None:
    vdir = p(cfg, cfg["data"]["videos_dir"])
    cap = cv2.VideoCapture(str(vdir / video))
    if not cap.isOpened():
        raise SystemExit(f"Không mở được {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    roi = None
    v = videos(cfg)
    row = v[v.video == video]
    if not row.empty:
        roi = load_roi_json(str(p(cfg, row.iloc[0].roi_file)))
    lab_path = p(cfg, cfg["data"]["labels_csv"])
    neg_path = p(cfg, cfg["data"].get("negatives_csv", "negatives.csv"))
    if annotator:
        lab_path = lab_path.with_name(f"{lab_path.stem}_{annotator}.csv")
        neg_path = neg_path.with_name(f"{neg_path.stem}_{annotator}.csv")
    events, negs = [], []
    eid = 1
    if lab_path.exists():
        import pandas as pd
        old = pd.read_csv(lab_path)
        old = old[old.video == video]
        eid = int(old.event_id.max()) + 1 if len(old) else 1
    tang, so_nguoi, start, nstart = "chan_ro", 1, None, None
    playing, speed, k = False, 1.0, 0
    cv2.namedWindow("mai-bench label", cv2.WINDOW_NORMAL)
    while True:
        cap.set(cv2.CAP_PROP_POS_FRAMES, k)
        ok, frame = cap.read()
        if not ok:
            k = max(0, n - 1); playing = False
            continue
        t = k / fps
        if roi:
            h, w = frame.shape[:2]
            pts = np.array([[x * w, y * h] for x, y in roi], np.int32)
            cv2.polylines(frame, [pts], True, (255, 0, 255), 2)
        info = f"t={t:7.2f}s  khung {k}/{n}  tang={tang}  so_nguoi={so_nguoi}  toc_do=x{speed:g}"
        if start is not None:
            info += f"  [BAT DAU {start:.2f}s]"
        if nstart is not None:
            info += f"  [AM TINH tu {nstart:.2f}s]"
        info += f"  da luu: {len(events)} su kien, {len(negs)} doan am tinh"
        cv2.rectangle(frame, (0, 0), (frame.shape[1], 30), (0, 0, 0), -1)
        cv2.putText(frame, info, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.imshow("mai-bench label", frame)
        key = cv2.waitKey(int(1000 / fps / speed) if playing else 0) & 0xFF
        if playing and key == 255:
            k = min(n - 1, k + 1); continue
        if key == ord(" "):
            playing = not playing
        elif key == ord("a"):
            k = max(0, k - 1)
        elif key == ord("d"):
            k = min(n - 1, k + 1)
        elif key == ord("j"):
            k = max(0, k - int(5 * fps))
        elif key == ord("l"):
            k = min(n - 1, k + int(5 * fps))
        elif key == ord("["):
            speed = max(0.25, speed / 2)
        elif key == ord("]"):
            speed = min(8, speed * 2)
        elif key in TANG:
            tang = TANG[key]
        elif key == ord("m"):
            so_nguoi = 2 if so_nguoi == 1 else 1
        elif key == ord("s"):
            start = t
        elif key == ord("e") and start is not None and t > start:
            events.append([video, eid, round(start, 2), round(t, 2), tang, so_nguoi, annotator or ""])
            eid += 1; start = None; so_nguoi = 1
        elif key == ord("n"):
            if nstart is None:
                nstart = t
            elif t > nstart:
                negs.append([video, round(nstart, 2), round(t, 2), "di_ngang_truoc"]); nstart = None
        elif key == ord("u") and events:
            events.pop(); eid -= 1
        elif key == ord("q"):
            break
    cap.release(); cv2.destroyAllWindows()
    _append(lab_path, ["video", "event_id", "t_start_s", "t_end_s", "tang", "so_nguoi", "annotator"], events)
    _append(neg_path, ["video", "t_start_s", "t_end_s", "tang"], negs)
    print(f"[label] lưu {len(events)} sự kiện → {lab_path.name}, {len(negs)} đoạn âm tính → {neg_path.name}")


def _append(path: Path, header, rows) -> None:
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(header)
        w.writerows(rows)


def kappa(cfg: dict, a: str, b: str, window: float = 1.0) -> dict:
    """Cohen's κ giữa hai người gán nhãn trên các cửa sổ 1 giây."""
    import pandas as pd
    from sklearn.metrics import cohen_kappa_score

    base = p(cfg, cfg["data"]["labels_csv"])
    A = pd.read_csv(base.with_name(f"{base.stem}_{a}.csv"))
    B = pd.read_csv(base.with_name(f"{base.stem}_{b}.csv"))
    ya, yb = [], []
    for vid in sorted(set(A.video) & set(B.video)):
        hi = max(A[A.video == vid].t_end_s.max(), B[B.video == vid].t_end_s.max()) + 5
        grid = np.arange(0, hi, window) + window / 2
        for D, y in ((A, ya), (B, yb)):
            L = D[D.video == vid]
            y += [int(((L.t_start_s <= g) & (g <= L.t_end_s)).any()) for g in grid]
    k = cohen_kappa_score(ya, yb)
    print(f"[kappa] {a} vs {b}: κ = {k:.3f} trên {len(ya)} cửa sổ {window:g}s")
    return {"kappa": float(k), "windows": len(ya)}
