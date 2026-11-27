"""Ghi log theo khung khi AI-Cam CHẠY THẬT (bật bằng biến môi trường MAI_BENCH_LOG_DIR).

Được gọi từ app/core/camera_worker.py (xem patches/camera_worker.patch). Ghi qua một luồng
riêng (queue) để không chặn suy luận. Mỗi camera một tệp/giờ: <dir>/<camera_id>/<YYYYmmdd_HH>.jsonl.gz

Bản ghi khung:  {"type":"frame","tw":epoch_s,"tc":epoch_s_capture,"seq":n,"ti":ms,
                 "tr":[[id,x1,y1,x2,y2,conf,ov,inside,state],...],"emit":[id,...]}
Bản ghi sự kiện:{"type":"event","tw":epoch_s,"ai_event_id":..,"backend_event_id":..,"event_time":iso}
"""
from __future__ import annotations

import gzip
import json
import os
import queue
import threading
import time
from pathlib import Path


class FrameLogger:
    def __init__(self, root: str, camera_id: str):
        self.dir = Path(root) / str(camera_id)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.q: "queue.Queue[dict]" = queue.Queue(maxsize=20000)
        self.dropped = 0
        self._fh = None; self._hour = None
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._run, daemon=True, name=f"mai-bench-{camera_id}")
        self._th.start()

    @classmethod
    def from_env(cls, camera_id: str):
        root = os.getenv("MAI_BENCH_LOG_DIR")
        return cls(root, camera_id) if root else None

    def put(self, rec: dict) -> None:
        try:
            self.q.put_nowait(rec)
        except queue.Full:
            self.dropped += 1   # không bao giờ chặn luồng suy luận

    def frame(self, tw: float, tc, seq, ti_ms: float, result: dict) -> None:
        tr = []
        for d in result.get("detections", []) or []:
            b = d.get("box") or [0, 0, 0, 0]
            tr.append([d.get("trackId"), *b, d.get("confidence"), d.get("roiOverlap"),
                       bool(d.get("insideRoi")), d.get("state")])
        emit = [d.get("trackId") for d in result.get("new_violations", []) or []]
        self.put({"type": "frame", "tw": round(tw, 4), "tc": round(tc, 4) if tc else None, "seq": seq,
                  "ti": round(ti_ms, 2), "tr": tr, "emit": emit})

    def event(self, ai_event_id, backend_event_id, event_time) -> None:
        self.put({"type": "event", "tw": round(time.time(), 4), "ai_event_id": ai_event_id,
                  "backend_event_id": backend_event_id,
                  "event_time": event_time.isoformat() if hasattr(event_time, "isoformat") else event_time})

    def _file(self):
        hour = time.strftime("%Y%m%d_%H")
        if hour != self._hour:
            if self._fh:
                self._fh.close()
            self._fh = gzip.open(self.dir / f"{hour}.jsonl.gz", "at", encoding="utf-8")
            self._hour = hour
        return self._fh

    def _run(self):
        last_flush = time.time()
        while not self._stop.is_set() or not self.q.empty():
            try:
                rec = self.q.get(timeout=0.5)
                self._file().write(json.dumps(rec, separators=(",", ":")) + "\n")
            except queue.Empty:
                pass
            if self._fh and time.time() - last_flush > 5:
                self._fh.flush(); last_flush = time.time()
        if self._fh:
            self._fh.close()

    def close(self):
        self._stop.set(); self._th.join(timeout=5)
