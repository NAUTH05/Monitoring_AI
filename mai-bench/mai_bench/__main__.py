"""Giao diện dòng lệnh: python -m mai_bench <lệnh> ...

Quy trình đầy đủ (xem README.md):
  record   ghi video + dấu thời gian thực từ camera
  label    gán nhãn sự kiện / đoạn âm tính          kappa   độ đồng thuận hai người gán nhãn
  replay   chạy YOLO + ByteTrack offline đúng f, theo thời gian video (1 lần / video)
  rules    sinh cảnh báo C0–C5 từ log phát hiện (chạy lại tuỳ ý)
  live     tóm tắt log hook khi chạy thật          collect  lấy sự kiện / Telegram / bằng chứng từ backend
  monitor  ghi CPU / RAM / GPU theo thời gian      snapshot  Figure 3 candidate (privacy review required)
  report   manuscript 4a Tables 3–8 / Figure 2; missing evidence stays NOT MEASURED
  check    kiểm tra cấu hình và dữ liệu đầu vào
"""
from __future__ import annotations

import argparse
import sys

from .common import load_config


def main(argv=None) -> None:
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr,"reconfigure"):sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="mai_bench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, **kw):
        s = sub.add_parser(name, **kw)
        if name != "record":
            s.add_argument("-c", "--config", required=True)
        return s

    s = add("record"); s.add_argument("--src", required=True); s.add_argument("--out", required=True)
    s.add_argument("--minutes", type=float, default=30); s.add_argument("--fps", type=float)
    s = add("label"); s.add_argument("--video", required=True); s.add_argument("--annotator")
    s = add("kappa"); s.add_argument("--a", required=True); s.add_argument("--b", required=True)
    s = add("replay"); s.add_argument("--video", nargs="*"); s.add_argument("--force", action="store_true")
    s = add("rules"); s.add_argument("--repo", help="deprecated; production.repo defines native task; C0–C5 remain historical")
    s = add("live"); s.add_argument("--since", type=float); s.add_argument("--until", type=float); s.add_argument("--tag", default="")
    s = add("collect"); s.add_argument("--since", help="ISO, vd 2026-12-01T08:00:00Z")
    s.add_argument("--until"); s.add_argument("--events-csv", help="dùng events_db.csv có sẵn thay vì truy vấn DB")
    s = add("monitor"); s.add_argument("--tag", required=True); s.add_argument("--interval", type=float, default=1.0)
    s = add("snapshot"); s.add_argument("--video", required=True); s.add_argument("--t", type=float, required=True)
    s = add("report"); s.add_argument("--repo")
    add("tune")
    add("check")
    a = ap.parse_args(argv)

    if a.cmd == "record":
        from .record import run
        return run(a.src, a.out, a.minutes, a.fps)
    cfg = load_config(a.config)
    if a.cmd == "label":
        from .label import run; run(cfg, a.video, a.annotator)
    elif a.cmd == "kappa":
        from .label import kappa; kappa(cfg, a.a, a.b)
    elif a.cmd == "replay":
        from .replay import run; run(cfg, a.video, a.force)
    elif a.cmd == "rules":
        from .rules import run; run(cfg, a.repo)
    elif a.cmd == "live":
        from .live import summarize_hook; print(summarize_hook(cfg, a.since, a.until, a.tag).to_string())
    elif a.cmd == "collect":
        from .live import collect_db, live_latency, load_events_csv
        if a.events_csv:
            ev = load_events_csv(a.events_csv)
        else:
            if not (a.since and a.until):
                raise SystemExit("cần --since và --until (hoặc --events-csv)")
            ev = collect_db(cfg, a.since, a.until)
        lat = live_latency(cfg, ev)
        print(f"[collect] {len(ev)} sự kiện; {int((lat.kind == 'TP').sum()) if len(lat) else 0} sự kiện ghép được với nhãn")
    elif a.cmd == "monitor":
        from .monitor import run; run(cfg, a.tag, a.interval)
    elif a.cmd == "snapshot":
        from .snapshot import run; run(cfg, a.video, a.t)
    elif a.cmd == "report":
        from .report import run; run(cfg, a.repo)
    elif a.cmd == "tune":
        from .report import tune; tune(cfg)
    elif a.cmd == "check":
        from .check import run; sys.exit(run(cfg))


if __name__ == "__main__":
    main()
