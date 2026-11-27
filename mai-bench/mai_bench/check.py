"""Kiểm tra cấu hình và dữ liệu trước khi chạy (lỗi phổ biến nhất là sai tên cột / thiếu tệp)."""
from __future__ import annotations

import pandas as pd

from .common import det_path, labels, negatives, p, videos
from .fsm import load_roi_json


def run(cfg: dict) -> int:
    err = warn = 0

    def E(m):
        nonlocal err; err += 1; print("  [LỖI] " + m)

    def W(m):
        nonlocal warn; warn += 1; print("  [LƯU Ý] " + m)

    print("== Cấu hình FSM =="); print("  ", cfg["fsm"])
    f = cfg["fsm"]
    if f["Td_ms"] % int(round(1000 / f["f"])) == 0:
        W(f"T_d = {f['Td_ms']} ms là bội số đúng của 1/f → dao động thời gian sẽ thêm 1 khung ở ~50% trường hợp (Mục 6.7)")
    print("== videos.csv ==")
    v = videos(cfg)
    vdir = p(cfg, cfg["data"]["videos_dir"])
    for r in v.itertuples():
        if not (vdir / r.video).exists():
            E(f"không thấy video {r.video} trong {vdir}")
        try:
            load_roi_json(str(p(cfg, r.roi_file)))
        except Exception as ex:
            E(f"ROI {r.roi_file}: {ex}")
        if not det_path(cfg, r.video).exists():
            W(f"chưa replay {r.video}")
    bad = set(v.split) - {"train", "val", "test"}
    if bad:
        E(f"giá trị split không hợp lệ: {bad}")
    leak = v.groupby("phien").split.nunique()
    if (leak > 1).any():
        E(f"một phiên nằm ở nhiều tập (rò rỉ): {list(leak[leak > 1].index)}")
    print("== labels.csv ==")
    L = labels(cfg)
    if L.split.isna().any():
        E(f"nhãn của video không có trong videos.csv: {sorted(L[L.split.isna()].video.unique())}")
    if (L.t_end_s <= L.t_start_s).any():
        E("có sự kiện t_end_s <= t_start_s")
    if not set(L.tang) <= {"chan_ro", "chan_che", "di_ngang_truoc"}:
        W(f"tầng lạ: {set(L.tang)}")
    t = L[L.split == "test"]
    print(f"   test: {len(t)} sự kiện, {t.phien.nunique()} phiên; theo tầng: {t.groupby('tang').size().to_dict()}")
    if len(t) and (t.tang == "chan_che").mean() < 0.25:
        W("tầng chan_che < 25% số sự kiện test (bài cam kết ≥ 25%)")
    if len(t) < 139:
        W(f"test có {len(t)} < 139 sự kiện (e = 0,05, chưa tính DEFF)")
    N = negatives(cfg)
    if N.empty:
        W("không có negatives.csv → không tính được FA/giờ cho tầng 'đi ngang phía trước ROI'")
    print("== chạy thật ==")
    live = cfg.get("live", {})
    if live.get("hook_log_dir") and not p(cfg, live["hook_log_dir"]).exists():
        W("chưa có thư mục log hook (áp patches/camera_worker.patch và đặt MAI_BENCH_LOG_DIR)")
    print(f"\n{err} lỗi, {warn} lưu ý")
    return 1 if err else 0
