"""Figure 3 candidate only: automated blur requires human privacy review.

python -m mai_bench snapshot -c config.yaml --video cam01_P01.mp4 --t 125.4
Làm mờ phần trên 30% mỗi hộp người (vùng mặt). KIỂM TRA LẠI ẢNH BẰNG MẮT trước khi đưa vào bài.
"""
from __future__ import annotations

import cv2
import numpy as np

from .common import det_path, out_dir, p, read_jsonl_gz, videos
from .fsm import Roi, load_roi_json


def run(cfg: dict, video: str, t: float, blur_frac: float = 0.3) -> str:
    from .provenance import verify_cache,write_manifest,sha256
    v = videos(cfg); row = v[v.video == video].iloc[0]
    verify_cache(cfg,row.to_dict())
    cap = cv2.VideoCapture(str(p(cfg, cfg["data"]["videos_dir"]) / video))
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, img = cap.read(); cap.release()
    if not ok:
        raise SystemExit("Không đọc được khung")
    it = read_jsonl_gz(det_path(cfg, video)); meta = next(it)["meta"]
    fr = min(it, key=lambda r: abs(r["t"] - t))
    if abs(fr['t']-t)>1/meta['f']:raise ValueError('No sufficiently close tracked frame; replay the requested interval')
    roi = Roi(load_roi_json(str(p(cfg, row.roi_file))), meta["w"], meta["h"])
    tau = cfg["fsm"]["tau"]
    for tid, x1, y1, x2, y2, conf in fr["tr"]:
        x1,y1,x2,y2=Roi.clamp(roi,(x1,y1,x2,y2)) or (0,0,0,0)
        x1, y1, x2, y2 = map(int, (x1, y1, x2, y2))
        hb = int((y2 - y1) * blur_frac)
        if hb > 2 and x2 > x1:
            sub = img[y1:y1 + hb, x1:x2]
            k = max(15, (x2 - x1) // 3 * 2 + 1)
            img[y1:y1 + hb, x1:x2] = cv2.GaussianBlur(sub, (k | 1, k | 1), 0)
        ov = roi.overlap((x1, y1, x2, y2))
        col = (0, 0, 255) if ov >= tau else (170, 170, 170)
        cv2.rectangle(img, (x1, y1), (x2, y2), col, 2)
        cv2.putText(img, f"ID {tid}  O={ov:.2f}", (x1, max(15, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1, cv2.LINE_AA)
    cv2.polylines(img, [roi.px.reshape(-1, 1, 2).astype(np.int32)], True, (255, 0, 255), 2)
    from pathlib import Path
    path = out_dir(cfg, "report") / f"fig3_candidate_{Path(video).stem}_{t:.1f}s.jpg"
    if path.exists():raise FileExistsError('Choose a new candidate time/run')
    cv2.imwrite(str(path), img)
    write_manifest(cfg,'snapshot',{'artifact':path.name,'sha256':sha256(path),'privacy_review':'REQUIRED; automated blur is not certification'})
    print(f"[snapshot] {path} – nhớ kiểm tra mặt đã được làm mờ đủ")
    return str(path)
