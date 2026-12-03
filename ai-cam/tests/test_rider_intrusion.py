from types import SimpleNamespace

import numpy as np
import pytest

from app.tasks.intrusion.association import RiderAssociator, TrackContinuity
from app.tasks.intrusion.state import IntrusionConfig, IntrusionTracker
from test_intrusion_task import _make_task, FRAME, INSIDE_BOX


def observation(tid, box, name="person"):
    return {"trackId": tid, "box": box, "className": name, "confidence": .9}


def pair(dx=0, person_id=1, vehicle_id=2):
    return (observation(person_id, [40+dx, 0, 70+dx, 65]),
            observation(vehicle_id, [20+dx, 40, 100+dx, 100], "motorcycle"))


def test_rider_requires_motion_and_repeated_human_evidence():
    a = RiderAssociator()
    p, v = pair()
    assert not a.update([p], [v], 0, 1)[0]
    assert not a.update([p], [v], 100, 2)[0]  # parked
    p, v = pair(10)
    association, _ = a.update([p], [v], 200, 3)
    assert association[1]["score"] == 1.
    # Vehicle alone is uncertain and never a fresh person observation.
    association, uncertain = a.update([], [pair(20)[1]], 300, 4)
    assert not association and uncertain[0]["reason"] == "HUMAN_OCCLUDED"
    assert a.update([], [], 1000, 10) == ({}, [])


def test_nearby_pedestrian_different_motion_does_not_associate():
    a = RiderAssociator()
    p, v = pair()
    a.update([p], [v], 0, 1)
    assert not a.update([p], [pair(20)[1]], 100, 2)[0]
    pedestrian = observation(3, [110, 0, 140, 100])
    assert not a.update([pedestrian], [v], 200, 3)[0]


def test_passengers_and_two_bikes_keep_separate_humans():
    a = RiderAssociator()
    p, v = pair()
    q, w = pair(200, 3, 4)
    passenger = observation(5, [60, 0, 80, 65])
    a.update([p, q, passenger], [v, w], 0, 1)
    p2, v2 = pair(10)
    q2, w2 = pair(210, 3, 4)
    passenger2 = observation(5, [70, 0, 90, 65])
    found, _ = a.update([p2, q2, passenger2], [v2, w2], 100, 2)
    assert set(found) == {1, 3, 5}
    assert found[1]["vehicle"]["trackId"] == found[5]["vehicle"]["trackId"] == 2


def test_fragmentation_recovery_is_bounded_and_ambiguous_matches_rejected():
    c = TrackContinuity()
    c.resolve([pair()[0]], 0, 1)
    new = pair(5, 99)[0]
    c.resolve([new], 100, 2)
    assert new["trackId"] == 1 and new["rawTrackId"] == 99
    late = pair(5, 123)[0]
    c.resolve([late], 1000, 10)
    assert late["trackId"] == 123
    c = TrackContinuity()
    c.resolve([pair()[0]], 0, 1)
    two = [pair(1, 11)[0], pair(2, 12)[0]]
    c.resolve(two, 100, 2)
    assert [p["trackId"] for p in two] == [11, 12]


def test_fast_confirmation_requires_two_strong_actual_observations():
    cfg = IntrusionConfig(min_inside_frames=3, intrusion_dwell_ms=1000, fast_entry=True)
    t = IntrusionTracker(cfg)
    assert not t.tick(1, 0, {1: True}, {1})[1].emit
    assert t.tick(2, 200, {1: True}, {1})[1].emit
    assert not t.tick(3, 300, {1: True}, {1})[1].emit
    t = IntrusionTracker(cfg)
    t.tick(1, 0, {1: True})
    assert not t.tick(2, 200, {1: True}, {1})[1].emit


def test_gap_and_outside_observations_do_not_count_towards_confirmation():
    t = IntrusionTracker(IntrusionConfig(min_inside_frames=2, intrusion_dwell_ms=0, observation_gap_ms=600))
    t.tick(1, 0, {1: True})
    t.tick(2, 100, {1: False})
    assert not t.tick(3, 200, {1: True})[1].emit
    assert not t.tick(5, 1000, {1: True})[1].emit
    assert t.tick(6, 1100, {1: True})[1].emit


def test_profiles_preserve_explicit_user_thresholds():
    task = _make_task()
    cfg = IntrusionConfig.for_camera(task.settings, {"sensitivityProfile": "HIGH", "dwellMs": 450})
    assert cfg.spatial_mode == "bbox" and cfg.intrusion_dwell_ms == 450
    task.settings.intrusion_explicit_fields = ("person_conf",)
    assert IntrusionConfig.for_camera(task.settings, {"sensitivityProfile": "HIGH"}).person_conf == .35
    assert IntrusionConfig.for_camera(task.settings).spatial_mode == "pose"
    with pytest.raises(ValueError):
        IntrusionConfig.for_camera(task.settings, {"riderAware": "false"})
    with pytest.raises(ValueError):
        IntrusionConfig.for_camera(task.settings, {"personConfidence": float("nan")})


def test_bbox_detects_hidden_legs_and_id_change_does_not_duplicate():
    task = _make_task()
    task.registry.new_detection_session = task.registry.new_pose_session
    task.configure({"sensitivityProfile": "CUSTOM"})
    task._pose_session.set([INSIDE_BOX], [1], [.9])  # absent joints
    assert not task.process(FRAME, {"observed_at_ms": 0})["violation"]
    assert task.process(FRAME, {"observed_at_ms": 100})["violation"]
    task._pose_session.set([INSIDE_BOX], [99], [.9])
    assert not task.process(FRAME, {"observed_at_ms": 200})["violation"]
    assert task.process(FRAME, {"observed_at_ms": 300})["detections"][0]["trackId"] == 1


def test_vehicle_only_and_car_never_create_human_intrusion():
    task = _make_task()
    task._vehicle_classes = [3, 1]
    task._class_names = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle"}
    for cls in [1, 2, 3]:
        task._pose_session.set([INSIDE_BOX], [10], [.99])
        task._pose_session.result.boxes.cls = np.asarray([cls])
        for _ in range(3):
            result = task.process(FRAME)
            assert result["count"] == 0 and not result["violation"]


def test_rider_footprint_entry_requires_visible_person_and_temporal_pair():
    task = _make_task()
    task.registry.new_detection_session = task.registry.new_pose_session
    task.configure({"sensitivityProfile": "CUSTOM", "riderAware": True, "minInsideFrames": 1})
    task._class_names = {0: "person", 3: "motorcycle"}
    task._vehicle_classes = [3]
    task.roi_provider.current = lambda: [[.25,.5],[.75,.5],[.75,.75],[.25,.75]]
    for step, dx in enumerate([0, 10]):
        p = [220+dx, 100, 260+dx, 230]  # visible torso above ROI; hidden legs
        v = [190+dx, 200, 310+dx, 320]
        task._pose_session.set([p,v], [1,2], [.9,.9])
        task._pose_session.result.boxes.cls = np.asarray([0,3])
        result = task.process(FRAME, {"observed_at_ms": step*200})
        assert result["violation"] == bool(step)
    det = result["new_violations"][0]
    assert det["contactMode"] == "rider_footprint"
    assert det["detectionSubtype"] == "MOTORCYCLE_RIDER" and det["associationScore"] == 1
    record = task.db_record(task.event_fields(result), "image.jpg", None)
    assert record["result"]["vehicleConfidence"] == .9


def test_removed_roi_cannot_fall_back_to_stale_static_roi():
    task = _make_task()
    task._static_roi = [(0,0), (1,0), (1,1)]
    task.roi_provider.current = lambda: None
    assert task._current_roi() is None


def test_high_static_marker_suppressed_but_moving_human_can_stop_inside():
    task = _make_task()
    task.registry.new_detection_session = task.registry.new_pose_session
    task.configure({"sensitivityProfile": "HIGH"})
    for step in range(10):
        task._pose_session.set([INSIDE_BOX], [1], [.99])
        result = task.process(FRAME, {"observed_at_ms": step*100})
        assert not result["violation"]
        assert result["detections"][0]["confirmationReason"] == "INSUFFICIENT_ENTRY_MOTION"
    emissions = []
    for step in range(10, 20):
        dx = (step-10)*10
        task._pose_session.set([[200+dx,200,300+dx,300]], [1], [.99])
        emissions.append(task.process(FRAME, {"observed_at_ms": step*100})["violation"])
    assert sum(emissions) == 1
    for step in range(20, 40):
        result = task.process(FRAME, {"observed_at_ms": step*100})
        assert not result["violation"] and task.session_active(result)
