"""Exercise real capture buffers, fair scheduler, inference and JPEG preview.

Only local video files. Events are counted in memory; no DB, recordings,
storage writes or backend calls. Runs fixed camera sets at 5/8/10 FPS.
"""
import argparse
import json
import logging
import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.core import camera_worker as cw
from app.core.camera_config import CameraRuntimeConfig, ModuleConfig
from app.core.model_registry import ModelRegistry
from app.core.stream_manager import StreamManager
from app.integrations.roi_config import MutableRoiProvider


class VideoSource:
    def __init__(self, path, offset):
        self.path, self.offset = path, offset
        self.is_open = False
        self.cap = None
        self.source_fps = 0

    def open(self):
        self.cap = cv2.VideoCapture(str(self.path))
        self.is_open = self.cap.isOpened()
        self.source_fps = self.cap.get(cv2.CAP_PROP_FPS)
        self.cap.set(cv2.CAP_PROP_POS_MSEC, self.offset*1000)
        self.next_read = time.monotonic()
        return self.is_open

    def read(self):
        time.sleep(max(0., self.next_read-time.monotonic()))
        self.next_read += 1/self.source_fps
        ok, frame = self.cap.read()
        return frame if ok else None

    def close(self):
        self.cap.release()
        self.is_open = False

    def reconnect(self):
        self.close()
        self.open()

    def describe(self):
        return {"kind": "offline-paced-video", "source_fps": self.source_fps}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("videos", nargs="+", type=Path)
    p.add_argument("--seconds", type=float, default=20)
    p.add_argument("--offset", type=float, default=2)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--rates", default="5,8,10")
    a = p.parse_args()
    if a.output.exists() or any(not f.is_file() for f in a.videos):
        p.error("Videos must be local files and output must be new")
    settings = Settings.from_env()
    settings.record_enabled = settings.db_enabled = settings.status_enabled = False
    settings.monitoring_api_url = settings.monitoring_api_key = None
    registry = ModelRegistry(settings, logging.getLogger("runtime-benchmark"))
    registry.load([])
    roi = [[.25,.3],[.8,.3],[.8,.95],[.25,.95]]
    cw.create_source_for = lambda runtime, *_: VideoSource(Path(runtime.ai_source_url), a.offset)
    runs = []
    for rate in [float(f) for f in a.rates.split(",")]:
        manager = StreamManager(settings, logging.getLogger("runtime-benchmark"))
        manager.registry = registry
        events = []
        for index, path in enumerate(a.videos):
            runtime = CameraRuntimeConfig(camera_id=str(index), name=path.name, ai_source_url=str(path),
                modules=[ModuleConfig("INTRUSION", True, {"roiPolygon": roi, "sensitivityProfile": "HIGH",
                                                         "riderAware": True, "processingFps": rate})])
            worker = cw.CameraWorker(settings, runtime, registry, None, None, logging.getLogger("worker"), MutableRoiProvider())
            worker._emit_event = lambda result, *_: events.append(len(result["new_violations"]))
            manager.workers[str(index)] = worker
            worker.start()
        # Warmup excluded from rate measurements; predictor remains shared.
        until = time.monotonic()+2
        while time.monotonic() < until:
            manager._process_due()
            time.sleep(.001)
        initial = {k: w.processed_frames for k, w in manager.workers.items()}
        for w in manager.workers.values():
            w._inference_ms.clear()
            w._process_times.clear()
        started = time.monotonic()
        while time.monotonic()-started < a.seconds:
            manager._process_due()
            time.sleep(.001)
        elapsed = time.monotonic()-started
        run = {"target_fps": rate, "elapsed_s": elapsed, "models": registry.describe(), "cameras": []}
        for k, w in manager.workers.items():
            status = w.status()
            status["measured_fps"] = (w.processed_frames-initial[k])/elapsed
            status["measured_frames"] = w.processed_frames-initial[k]
            w.stop()
            run["cameras"].append(status)
        runs.append(run)
        print(json.dumps({"target_fps": rate, "actual": [c["measured_fps"] for c in run["cameras"]]}), flush=True)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps({"scope": "capture+inference+JPEG, no backend/evidence IO", "runs": runs}, indent=2))


if __name__ == "__main__":
    main()
