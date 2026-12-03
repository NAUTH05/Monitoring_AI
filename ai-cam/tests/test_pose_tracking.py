"""Per-camera tracking with real ByteTrack/Results, without model weights/GPU."""
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("ultralytics")
from ultralytics.engine.results import Results
from app.core.pose_tracking import PoseTrackingSession


def result(boxes, marks):
    points = np.zeros((len(boxes), 17, 3), dtype=np.float32)
    for row, mark in zip(points, marks):
        row[15] = [mark, 250, .9]
    return Results(np.zeros((480, 640, 3), dtype=np.uint8), path="frame.jpg",
                   names={0: "person"}, boxes=np.asarray(boxes, dtype=np.float32).reshape(-1, 6),
                   keypoints=points)


def test_pose_alignment_after_tracker_reorders_detections():
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    a = [50, 100, 150, 400, .9, 0]
    b = [350, 100, 450, 400, .9, 0]
    model = SimpleNamespace(predict=lambda *_args, **_kw: [result([a,b], [100,400])])
    session = PoseTrackingSession(model)
    first = session.track(frame)
    ids = dict(zip(first.keypoints.data[:,15,0], first.boxes.id))
    model.predict = lambda *_args, **_kw: [result([b,a], [400,100])]
    second = session.track(frame)
    for mark, tid in zip(second.keypoints.data[:,15,0], second.boxes.id):
        assert ids[mark] == tid


def test_empty_frame_ages_only_its_camera_tracker():
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    model = SimpleNamespace(predict=lambda *_args, **_kw: [result([[50,100,150,400,.9,0]], [100])])
    a, b = PoseTrackingSession(model), PoseTrackingSession(model)
    assert len(a.track(frame).boxes) == 1
    assert len(b.track(frame).boxes) == 1
    model.predict = lambda *_args, **_kw: [result([], [])]
    assert len(a.track(frame).boxes) == 0
    assert a.tracker.frame_id == 2
    assert b.tracker.frame_id == 1


def test_adding_camera_does_not_reuse_ids_in_existing_camera():
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    boxes = [[50,100,150,400,.9,0], [300,100,400,400,.9,0]]
    model = SimpleNamespace(predict=lambda *_args, **_kw: [result(boxes, [100,350])])
    a = PoseTrackingSession(model)
    first_ids = set(a.track(frame).boxes.id.tolist())
    b = PoseTrackingSession(model)
    model.predict = lambda *_args, **_kw: [result(boxes[:1], [100])]
    b.track(frame)
    model.predict = lambda *_args, **_kw: [result(boxes + [[500,100,600,400,.9,0]], [100,350,550])]
    a.track(frame)  # new track is unconfirmed until its second observation
    tracked = a.track(frame)
    ids = tracked.boxes.id.tolist()
    assert len(ids) == len(set(ids)) == 3
    assert first_ids < set(ids)


def test_person_cannot_inherit_overlapping_vehicle_identity():
    frame = np.zeros((480,640,3), np.uint8)
    vehicle = [50,100,150,400,.9,3]
    person = [50,100,150,400,.9,0]
    model = SimpleNamespace(predict=lambda *_a, **_k: [result([vehicle], [100])])
    session = PoseTrackingSession(model)
    vehicle_id = session.track(frame).boxes.id[0]
    model.predict = lambda *_a, **_k: [result([person], [100])]
    tracked = session.track(frame)
    assert tracked.boxes.cls[0] == 0 and tracked.boxes.id[0] != vehicle_id


def test_mixed_class_output_preserves_every_detection():
    frame = np.zeros((480,640,3), np.uint8)
    # Detection models have no keypoints; pose mode remains person-only.
    model = SimpleNamespace(predict=lambda *_a, **_k: [Results(frame, path="x", names={0:"person",3:"motorcycle"},
        boxes=np.asarray([[10,10,80,100,.9,0],[10,50,100,160,.9,3]], np.float32))])
    a, b = PoseTrackingSession(model), PoseTrackingSession(model)
    assert set(a.track(frame).boxes.cls) == {0,3}
    assert set(b.track(frame).boxes.cls) == {0,3}
    assert a._class_trackers[0] is not b._class_trackers[0]
