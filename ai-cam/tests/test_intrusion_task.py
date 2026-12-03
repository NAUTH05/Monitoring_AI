"""End-to-end ROI business-logic tests for IntrusionTask using a FAKE model.

No GPU / no YOLO weights are required: the fake detector returns synthetic
boxes so we can assert the enter / remain / leave / single-event / cooldown
behaviour deterministically.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pytest

from app.tasks.intrusion.task import IntrusionTask

FRAME = np.zeros((480, 640, 3), dtype=np.uint8)

# ROI = middle half of the frame: x in [160,480], y in [120,360].
ROI = [
    {"x": 0.25, "y": 0.25},
    {"x": 0.75, "y": 0.25},
    {"x": 0.75, "y": 0.75},
    {"x": 0.25, "y": 0.75},
]

# Pose contact, not bounding-box overlap, decides insideRoi.
INSIDE_BOX = [200, 200, 300, 300]
OUTSIDE_BOX = [10, 10, 60, 60]
BODY_OVERLAP_BOX = [200, 180, 300, 420]


def pose_points(box, **joints):
    points = [[0., 0., 0.] for _ in range(17)]
    x1, y1, x2, y2 = box
    points[13] = [(x1+x2)/2, y1+(y2-y1)*0.75, 0.9]
    points[14] = [*points[13]]
    points[15] = [(x1+x2)/2, y2, 0.9]
    points[16] = [*points[15]]
    for key, value in joints.items():
        points[int(key)] = value
    return points


class FakePoseSession:
    def __init__(self):
        self.set([], [], [])

    def set(self, boxes, ids, confs, poses=None):
        self.result = SimpleNamespace(
            boxes=SimpleNamespace(xyxy=np.asarray(boxes), id=np.asarray(ids), conf=np.asarray(confs)),
            keypoints=None if poses is None else SimpleNamespace(data=np.asarray(poses)),
        )

    def track(self, frame, **kwargs):
        return self.result


def _make_task(roi=None, **overrides) -> IntrusionTask:
    roi = ROI if roi is None else roi
    model = FakePoseSession()
    registry = SimpleNamespace(new_pose_session=lambda: model, yolo_predict_kwargs=lambda: {})
    settings = SimpleNamespace(
        person_conf=0.35, pose_keypoint_conf=0.5, overlap_threshold=0.15,
        min_inside_frames=2, intrusion_dwell_ms=0, event_cooldown_ms=0,
        roi_exit_frames=2, track_lost_frames=30, roi_polygon_inline=None,
    )
    for k, v in overrides.items():
        setattr(settings, k, v)
    provider = SimpleNamespace(current=lambda: roi, describe=lambda: {"source": "test"})
    task = IntrusionTask(registry, settings, logging.getLogger("test"), roi_provider=provider)
    task.load()
    return task


def _feed(task, box, track_id=1, conf=0.9, poses=None):
    task._pose_session.set([box], [track_id], [conf], [pose_points(box)] if poses is None else poses)
    return task.process(FRAME)


def test_detection_payload_shape():
    det = _feed(_make_task(), INSIDE_BOX)["detections"][0]
    assert {"trackId", "box", "confidence", "roiOverlap", "insideRoi", "state", "contactPoints"} <= det.keys()
    assert det["insideRoi"] is True
    assert det["contactMode"] == "knee_or_ankle"
    assert det["roiOverlap"] == 1.0


def test_body_overlap_alone_never_fires():
    task = _make_task()
    # Knees y=360 and feet y=420 lie below this ROI, while the torso is inside.
    top = [{"x": .25,"y": .20},{"x": .75,"y": .20},{"x": .75,"y": .50},{"x": .25,"y": .50}]
    task.roi_provider.current = lambda: top
    for _ in range(5):
        result = _feed(task, BODY_OVERLAP_BOX)
        assert result["detections"][0]["roiOverlap"] > .15
        assert not result["detections"][0]["insideRoi"]
        assert not result["violation"]


@pytest.mark.parametrize("joint", [13,14,15,16])
@pytest.mark.parametrize("point", [[160,200,.9], [250,250,.9]])
def test_either_knee_or_ankle_inside_or_on_boundary_counts(joint, point):
    task = _make_task()
    points = [[0.,0.,0.] for _ in range(17)]
    points[joint] = point
    assert not _feed(task, INSIDE_BOX, poses=[points])["violation"]
    assert _feed(task, INSIDE_BOX, poses=[points])["violation"]


@pytest.mark.parametrize("point", [[250,250,.1], [0,0,.9], [float('nan'),200,.9], [-1,200,.9], [640,200,.9]])
def test_unreliable_or_invalid_joints_never_confirm(point):
    task = _make_task()
    points = [[0.,0.,0.] for _ in range(17)]
    points[15] = point
    for _ in range(3):
        result = _feed(task, INSIDE_BOX, poses=[points])
        assert not result["violation"]
        assert not result["detections"][0]["insideRoi"]


def test_absent_pose_never_falls_back_to_bbox():
    task = _make_task()
    task._pose_session.set([INSIDE_BOX], [1], [.9])
    for _ in range(3):
        result = task.process(FRAME)
        assert not result["detections"][0]["insideRoi"]
        assert not result["violation"]


def test_only_upper_body_keypoints_inside_never_count():
    points = [[250.,250.,.99] for _ in range(13)] + [[20.,20.,.99] for _ in range(4)]
    result = _feed(_make_task(), INSIDE_BOX, poses=[points])
    assert not result["detections"][0]["insideRoi"]


def test_keypoint_confidence_is_configurable():
    points = pose_points(INSIDE_BOX)
    result = _feed(_make_task(pose_keypoint_conf=.95), INSIDE_BOX, poses=[points])
    assert not result["detections"][0]["insideRoi"]


def test_multiple_people_keep_their_own_keypoints():
    task = _make_task()
    task._pose_session.set([INSIDE_BOX, INSIDE_BOX], [9,2], [.9,.8],
                           [pose_points(OUTSIDE_BOX), pose_points(INSIDE_BOX)])
    by_id = {d["trackId"]: d for d in task.process(FRAME)["detections"]}
    assert not by_id[9]["insideRoi"]
    assert by_id[2]["insideRoi"]


def test_person_enters_roi_fires_once():
    task = _make_task()
    r1 = _feed(task, INSIDE_BOX)          # frame 1 -> debounce not met
    assert r1["violation"] is False
    r2 = _feed(task, INSIDE_BOX)          # frame 2 -> confirmed
    assert r2["violation"] is True
    assert len(r2["new_violations"]) == 1
    assert task.is_event(r2) is True


def test_person_remains_in_roi_no_extra_event():
    task = _make_task()
    _feed(task, INSIDE_BOX)
    _feed(task, INSIDE_BOX)
    for _ in range(5):
        r = _feed(task, INSIDE_BOX)
        assert r["violation"] is False


def test_person_leaves_roi_then_reentry_fires_again():
    task = _make_task()
    _feed(task, INSIDE_BOX)
    assert _feed(task, INSIDE_BOX)["violation"] is True
    _feed(task, OUTSIDE_BOX)              # outside_frames = 1
    r = _feed(task, OUTSIDE_BOX)          # outside_frames = 2 -> EXITED
    assert r["detections"][0]["state"] == "EXITED"
    _feed(task, INSIDE_BOX)               # re-entry frame 1 -> debounce
    assert _feed(task, INSIDE_BOX)["violation"] is True  # re-entry fires again


def test_no_roi_never_fires():
    task = _make_task()
    task.roi_provider = SimpleNamespace(current=lambda: None, describe=lambda: {})
    for _ in range(5):
        r = _feed(task, INSIDE_BOX)
    assert r["violation"] is False
    assert r["detections"][0]["insideRoi"] is False


def test_event_fields_and_images():
    task = _make_task()
    _feed(task, INSIDE_BOX)
    result = _feed(task, INSIDE_BOX)
    fields = task.event_fields(result)
    assert fields["confidence"] == 0.9
    assert fields["track_id"] == 1
    assert fields["roi_overlap"] == 1.0
    images = task.event_images(FRAME, result)
    assert images is not None
    annotated, thumb = images
    assert annotated.shape == FRAME.shape
    assert thumb is None


def test_annotate_does_not_mutate_input():
    task = _make_task()
    result = _feed(task, INSIDE_BOX)
    before = FRAME.copy()
    out = task.annotate(FRAME, result)
    assert np.array_equal(FRAME, before)
    assert out.shape == FRAME.shape
