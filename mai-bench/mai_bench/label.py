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
    from .provenance import write_manifest,sha256
    write_manifest(cfg,'label',{'annotator':annotator,'video':video,
                              'label_sha256':sha256(lab_path),'negative_sha256':sha256(neg_path),
                              'review_coverage':'NOT INFERRED: declare reviewed intervals separately'})
    print(f"[label] lưu {len(events)} sự kiện → {lab_path.name}, {len(negs)} đoạn âm tính → {neg_path.name}")


def _append(path: Path, header, rows) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(header)
        w.writerows(rows)


def kappa(cfg: dict, a: str, b: str, window: float = 1.0) -> dict:
    """Binary midpoint agreement on explicitly shared, completely reviewed windows."""
    import json
    import pandas as pd
    from .common import out_dir
    from .provenance import write_manifest,sha256

    if a==b or not np.isfinite(window) or window<=0:raise ValueError('Two different annotators and positive window required')
    base = p(cfg, cfg["data"]["labels_csv"])
    files=[base.with_name(f'{base.stem}_{name}.csv') for name in (a,b)]
    A,B=[pd.read_csv(file) for file in files]
    coverage=cfg['data'].get('review_coverage_csv')
    if not coverage:raise ValueError('kappa requires data.review_coverage_csv; absence of positive labels is not evidence of review')
    reviewed=pd.read_csv(p(cfg,coverage))
    if not {'video','annotator','t_start_s','t_end_s'}<=set(reviewed):raise ValueError('Invalid review coverage schema')
    for data in (A,B,reviewed):
        if not set(data.video)<=set(videos(cfg).video):raise ValueError('Unknown video in annotation/coverage')
        if not np.isfinite(data[['t_start_s','t_end_s']].to_numpy(float)).all() or (data.t_start_s<0).any() or (data.t_end_s<=data.t_start_s).any():
            raise ValueError('Invalid annotation/coverage intervals')
    ya,yb,cohort=[],[],[]
    for vid in sorted(reviewed.video.unique()):
        shared=[]
        for x in reviewed[(reviewed.video==vid)&(reviewed.annotator==a)].itertuples():
            for y in reviewed[(reviewed.video==vid)&(reviewed.annotator==b)].itertuples():
                lo,hi=max(x.t_start_s,y.t_start_s),min(x.t_end_s,y.t_end_s)
                if hi>lo:shared.append((lo,hi))
        merged=[]
        for lo,hi in sorted(shared):
            if merged and lo<=merged[-1][1]:merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
            else:merged.append((lo,hi))
        for lo,hi in merged:
            grid=np.arange(lo+window/2,hi-window/2+1e-9,window)
            cohort.append({'video':vid,'start_s':lo,'end_s':hi,'windows':len(grid)})
            for data,target in ((A,ya),(B,yb)):
                intervals=data[data.video==vid]
                target.extend(int(((intervals.t_start_s<=g)&(g<intervals.t_end_s)).any()) for g in grid)
    if not ya:raise ValueError('No complete windows jointly reviewed by these annotators')
    x,y=np.asarray(ya),np.asarray(yb)
    agreement=float((x==y).mean()); pa=float(x.mean());pb=float(y.mean())
    expected=pa*pb+(1-pa)*(1-pb)
    k=(agreement-expected)/(1-expected) if expected<1 else None
    result={'status':'MEASURED' if k is not None else 'UNDEFINED_CONSTANT_LABELS','kappa':k,
            'windows':len(ya),'window_s':window,'midpoint_definition':'one binary intrusion-presence label per full shared window',
            'annotators':[a,b],'positive_prevalence':[pa,pb],'observed_agreement':agreement,'cohort':cohort,
            'annotation_sha256':[sha256(file) for file in files],'coverage_sha256':sha256(p(cfg,coverage))}
    result['provenance']=write_manifest(cfg,'kappa')
    (out_dir(cfg,'report')/'inter_annotator_agreement.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(f'[kappa] {a} vs {b}: {k}; {len(ya)} jointly reviewed windows')
    return result
