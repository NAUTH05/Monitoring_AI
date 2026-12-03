"""Share pose weights while keeping ByteTrack state private to each camera."""
from __future__ import annotations


class PoseTrackingSession:
    def __init__(self, model) -> None:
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

    def track(self, frame, **kwargs):
        result = self.model.predict(frame, **kwargs)[0].cpu().numpy()
        tracks = self.tracker.update(result.boxes, frame)
        if len(tracks) == 0:
            return result[:0]
        # The final ByteTrack column identifies the original detection, so pose
        # keypoints stay aligned even when tracks are reordered or filtered.
        result = result[tracks[:, -1].astype(int)]
        result.update(boxes=tracks[:, :-1])
        return result
