"""Tạo bộ dữ liệu DEMO giả lập để chạy thử toàn bộ quy trình mai-bench (không cần camera, GPU).

python tests/make_demo.py demo        → tạo thư mục demo/ (config, nhãn, log phát hiện, log hook, sự kiện DB giả)
python -m mai_bench check  -c demo/config.yaml
python -m mai_bench rules  -c demo/config.yaml
python -m mai_bench live   -c demo/config.yaml
python -m mai_bench report -c demo/config.yaml

SỐ LIỆU DEMO LÀ GIẢ – chỉ để kiểm tra công cụ, KHÔNG dùng cho bài báo.
"""
import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

W, H, F = 1280, 720, 5.0
ROI = [(0.30, 0.45), (0.70, 0.45), (0.78, 0.92), (0.22, 0.92)]   # vùng trên ảnh (chuẩn hoá)


def inside_poly(x, y, poly):
    from matplotlib.path import Path as MP
    return MP([(a * W, b * H) for a, b in poly]).contains_point((x, y))


def main(root: str):
    rng = np.random.default_rng(42)
    R = Path(root); (R / "data/videos").mkdir(parents=True, exist_ok=True)
    (R / "data/roi").mkdir(parents=True, exist_ok=True)
    json.dump([{"x": x, "y": y} for x, y in ROI], open(R / "data/roi/cam01.json", "w"))
    det_dir = R / "runs/demo/detections"; det_dir.mkdir(parents=True, exist_ok=True)
    vids, labs, negs = [], [], []
    sessions = [(f"P{i:02d}", s) for i, s in enumerate(["val"] * 4 + ["test"] * 10, 1)]
    for phien, split in sessions:
        video = f"cam01_{phien}.mp4"
        T = 15 * 60
        n = int(T * F)
        tracks = {}           # frame -> list of (tid, box)
        next_id = [1]

        def new_id():
            next_id[0] += 1
            return next_id[0]

        def walk(t0, dur, path_fn, occl=False, sw=0.004):
            tid = new_id()
            k0, k1 = int(t0 * F), int((t0 + dur) * F)
            for k in range(k0, min(n, k1)):
                if rng.random() < 0.08:            # bỏ sót phát hiện
                    continue
                if rng.random() < sw:              # đổi định danh
                    tid = new_id()
                u = (k - k0) / max(1, k1 - k0)
                fx, fy, hgt = path_fn(u)
                w = hgt * 0.38
                y2 = fy if not occl else fy - hgt * 0.45   # chân bị che → hộp bị cắt
                box = [fx - w / 2 + rng.normal(0, 3), fy - hgt + rng.normal(0, 3), fx + w / 2 + rng.normal(0, 3), y2 + rng.normal(0, 3)]
                tracks.setdefault(k, []).append([tid, *[round(b, 1) for b in box], round(rng.uniform(.5, .95), 3)])

        eid, t = 1, 20.0
        while t < T - 60:
            kind = rng.choice(["in", "in_occl", "front", "pass_far"], p=[.45, .2, .2, .15])
            if kind in ("in", "in_occl"):
                D = float(rng.choice([rng.uniform(0.6, 1.5), rng.uniform(2, 25)], p=[.2, .8]))
                walk_in, walk_out = 2.0, 2.0
                x_in = rng.uniform(0.38, 0.62) * W; y_in = rng.uniform(0.6, 0.85) * H

                def path(u, D=D, x_in=x_in, y_in=y_in):
                    tot = walk_in + D + walk_out
                    s = u * tot
                    if s < walk_in:
                        fx, fy = 0.1 * W + (x_in - 0.1 * W) * s / walk_in, y_in
                    elif s < walk_in + D:
                        fx, fy = x_in + 10 * np.sin(s), y_in
                    else:
                        fx, fy = x_in + (0.95 * W - x_in) * (s - walk_in - D) / walk_out, y_in
                    return fx, fy, 0.25 * H + 0.35 * H * (fy / H)
                walk(t, walk_in + D + walk_out, path, occl=(kind == "in_occl"))
                # nhãn: khoảng chân thực sự trong vùng
                tot = walk_in + D + walk_out; us = np.linspace(0, 1, 400)
                ins = [inside_poly(*path(u)[:2], ROI) for u in us]
                if any(ins):
                    i0, i1 = ins.index(True), len(ins) - 1 - ins[::-1].index(True)
                    labs.append([video, eid, round(t + us[i0] * tot, 2), round(t + us[i1] * tot, 2),
                                 "chan_che" if kind == "in_occl" else "chan_ro", 1]); eid += 1
                t += tot + rng.uniform(15, 40)
            elif kind == "front":
                dur = 6.0; y = rng.uniform(0.95, 1.0) * H       # đứng ngay dưới mép ROI, thân chồng lên ROI

                def path(u, y=y):
                    return 0.05 * W + 0.9 * W * u, y, 0.25 * H + 0.35 * H * (y / H)
                walk(t, dur, path); negs.append([video, round(t, 2), round(t + dur, 2), "di_ngang_truoc"])
                t += dur + rng.uniform(15, 40)
            else:
                dur = 6.0; y = 0.3 * H

                def path(u, y=y):
                    return 0.05 * W + 0.9 * W * u, y, 0.15 * H
                walk(t, dur, path); t += dur + rng.uniform(15, 40)
        with gzip.open(det_dir / f"cam01_{phien}.jsonl.gz", "wt") as fh:
            fh.write(json.dumps({"meta": {"video": video, "fps_src": 25, "f": F, "w": W, "h": H, "model": "DEMO"}}) + "\n")
            for k in range(n):
                fh.write(json.dumps({"k": k, "t": round(k / F, 3), "ti": round(float(rng.gamma(9, 3)), 2), "tr": tracks.get(k, [])}) + "\n")
        (R / "data/videos" / video).touch()
        vids.append([video, phien, split, "cam-0001", "data/roi/cam01.json",
                     f"data/videos/cam01_{phien}.frames.csv" if phien == "P14" else None])
    pd.DataFrame(vids, columns=["video", "phien", "split", "camera_id", "roi_file", "frames_csv"]).to_csv(R / "data/videos.csv", index=False)
    pd.DataFrame(labs, columns=["video", "event_id", "t_start_s", "t_end_s", "tang", "so_nguoi"]).to_csv(R / "data/labels.csv", index=False)
    pd.DataFrame(negs, columns=["video", "t_start_s", "t_end_s", "tang"]).to_csv(R / "data/negatives.csv", index=False)

    # log hook giả (chạy thật): 2 camera, rơi khung 8% / 30%
    t0 = 1_764_000_000.0
    for cam, d in (("cam-0001", 0.08), ("cam-0002", 0.30)):
        p = R / "data/hook_logs" / cam; p.mkdir(parents=True, exist_ok=True)
        base = t0 + np.arange(0, 1800, 1 / F); keep = rng.random(base.size) >= d
        tw = np.sort(base[keep] + rng.normal(0, 0.025, keep.sum()))
        with gzip.open(p / "20251124_09.jsonl.gz", "wt") as fh:
            for i, x in enumerate(tw):
                fh.write(json.dumps({"type": "frame", "tw": float(x), "tc": float(x - .01), "seq": i,
                                     "ti": float(rng.gamma(9, 3)), "tr": [], "emit": []}) + "\n")
    # phiên P14 coi như chạy thật: frames.csv + sự kiện DB giả
    fr = pd.DataFrame({"k": np.arange(int(15 * 60 * 25))}); fr["t_video_s"] = fr.k / 25; fr["t_wall_epoch"] = t0 + fr.t_video_s
    fr.to_csv(R / "data/videos/cam01_P14.frames.csv", index=False)
    L = pd.DataFrame(labs, columns=["video", "event_id", "t_start_s", "t_end_s", "tang", "so_nguoi"])
    L = L[L.video == "cam01_P14.mp4"]
    ev = []
    for i, r in enumerate(L.itertuples()):
        ts = pd.Timestamp(t0 + r.t_start_s + 1.2 + rng.gamma(2, .1), unit="s", tz="UTC")
        ca = ts + pd.Timedelta(seconds=float(rng.gamma(3, .02)))
        sa = ca + pd.Timedelta(seconds=float(rng.gamma(4, .3)))
        ev.append({"id": f"ev-{i}", "camera_id": "cam-0001", "event_type": "INTRUSION", "confidence": .8,
                   "image_url": "", "timestamp": ts, "created_at": ca, "sent_at": sa,
                   "status": "SENT", "photo_ok": bool(rng.random() > .1), "photo_fallback": False, "error": None,
                   "t_api_s": (ca - ts).total_seconds(), "t_notify_s": (sa - ca).total_seconds(),
                   "evidence_ok": bool(rng.random() > .03)})
    live = R / "runs/demo/live"; live.mkdir(parents=True, exist_ok=True)
    E = pd.DataFrame(ev); E["photo_fallback"] = ~E.photo_ok; E.to_csv(live / "events_db.csv", index=False)
    pd.DataFrame([["cams1", 1, t0, t0 + 1800], ["cams2", 2, t0, t0 + 1800]],
                 columns=["tag", "cameras", "start_epoch", "end_epoch"]).to_csv(R / "data/scale.csv", index=False)

    cfg = yaml.safe_load(open(Path(__file__).resolve().parents[1] / "config.example.yaml", encoding="utf-8"))
    cfg["project"]["out_dir"] = "runs/demo"
    cfg["live"].update({"hook_log_dir": "data/hook_logs", "db_url": "", "backend_logs": [], "storage_root": None,
                        "scale_csv": "data/scale.csv"})
    cfg["replay"]["model"] = "DEMO"
    cfg["eval"]["bootstrap"] = 300
    yaml.safe_dump(cfg, open(R / "config.yaml", "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
    print(f"[demo] {len(labs)} sự kiện, {len(negs)} đoạn âm tính, {len(sessions)} phiên → {R}/config.yaml")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo")
