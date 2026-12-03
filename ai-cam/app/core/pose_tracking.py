"""Share pose weights while keeping ByteTrack state private to each camera."""
from __future__ import annotations


class PoseTrackingSession:
    def __init__(self, model) -> None:
        import os
        self._benchmark_enabled=os.getenv("MAI_BENCH_ENABLED","").lower()=="true"
        from ultralytics.trackers.byte_tracker import BYTETracker
        from ultralytics.utils import IterableSimpleNamespace, YAML
        from ultralytics.utils.checks import check_yaml

        self.model = model
        args = IterableSimpleNamespace(**YAML.load(check_yaml("bytetrack.yaml")))

        class CameraByteTracker(BYTETracker):
            @staticmethod
            def reset_id():
                # Ultralytics uses a process-wide ID counter. Starting another
                # camera must not rewind it and reuse IDs in an active camera.
                pass

        self.tracker = CameraByteTracker(args)
        self._tracker_class = CameraByteTracker
        self._args = args
        self._class_trackers = {}
        self.last_diagnostics = {}

    def track(self, frame, **kwargs):
        result = self.model.predict(frame, **kwargs)[0].cpu().numpy()
        import numpy as np
        self.last_diagnostics = {"yolo_detections": len(result.boxes), "yolo_speed_ms": dict(result.speed)}
        # ByteTrack matching is class-agnostic. Keep person and vehicle histories
        # separate so an overlapping motorcycle can never inherit a person ID.
        classes = result.boxes.cls.astype(int)
        for cls in set(classes.tolist()):
            if cls not in self._class_trackers:
                self._class_trackers[cls] = self.tracker if not self._class_trackers else self._tracker_class(self._args)
        outputs = []
        for cls, tracker in self._class_trackers.items():
            indices = np.flatnonzero(classes == cls)
            tracks = tracker.update(result.boxes[indices], frame)
            if len(tracks):
                selected = result[indices[tracks[:, -1].astype(int)]]
                selected.update(boxes=tracks[:, :-1])
                outputs.append(selected)
        if not outputs:
            if self._benchmark_enabled:self.benchmark_result=result[:0]
            return result[:0]
        combined = outputs[0]
        if len(outputs) > 1:
            combined.update(boxes=np.concatenate([o.boxes.data for o in outputs]))
        if self._benchmark_enabled:self.benchmark_result=combined
        return combined
