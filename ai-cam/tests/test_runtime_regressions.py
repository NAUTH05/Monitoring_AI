import logging
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from app.config import Settings
from app.core.model_registry import ModelRegistry
from app.core import stream_manager as sm
from app.core.camera_worker import CameraWorker
from app.core.frame_buffer import LatestFrame
from app.tasks.license_plate.task import LicensePlateTask
from test_stream_manager import _mgr, _cfg


def test_poll_cadence_failure_cache_and_invalid_response(monkeypatch):
    mgr = _mgr(monkeypatch)
    clock = [100.]
    monkeypatch.setattr(sm.time, "monotonic", lambda: clock[0])
    payload = {"data": [{"cameraId": "a", "modules": [{"code": "INTRUSION", "enabled": True}]}]}
    fetch = Mock(return_value=payload)
    monkeypatch.setattr(sm.monitoring_api, "fetch_runtime_config", fetch)
    assert len(mgr._fetch_configs()) == 1
    mgr._reconcile(mgr._last_valid_configs)
    original = mgr.workers["a"]
    for n in [100., 101., 109.99]:
        clock[0] = n
        assert mgr._fetch_configs() is None
    assert fetch.call_count == 1
    for value in [None, {"error": "bad"}, {"data": [None]}, {"data": [{"name": "bad"}]}]:
        clock[0] += 10
        fetch.return_value = value
        assert mgr._fetch_configs() is None
        assert len(mgr._last_valid_configs) == 1 and mgr.workers["a"] is original
    clock[0] += 10
    fetch.return_value = {"data": []}
    assert mgr._fetch_configs() == []  # valid empty set disables cameras


def test_http_poll_does_not_block_scheduler_or_duplicate_inflight(monkeypatch):
    mgr = _mgr(monkeypatch)
    future = Future()
    mgr._config_executor = Mock(submit=Mock(return_value=future))
    assert mgr._poll_configs() is None
    for _ in range(100):
        assert mgr._poll_configs() is None
    assert mgr._config_executor.submit.call_count == 1
    future.set_result([_cfg()])
    assert mgr._poll_configs()[0].camera_id == "c1"


def test_scheduler_rotation_and_fresh_clock_per_camera(monkeypatch):
    mgr = _mgr(monkeypatch)
    mgr.settings.processing_fps = 10
    clock = [100.]
    monkeypatch.setattr(sm.time, "monotonic", lambda: clock[0])
    order = []
    def worker(name):
        def tick(now):
            order.append((name, now))
            clock[0] += .1 if name == "slow" else .01
        return SimpleNamespace(due=lambda now, interval: True, tick=tick)
    mgr.workers = {"slow": worker("slow"), "fast": worker("fast")}
    mgr._process_due()
    mgr._process_due()
    assert [name for name, _ in order] == ["slow", "fast", "fast", "slow"]
    assert order[1][1] > order[0][1]


def test_models_follow_actual_tasks_and_load_only_once(monkeypatch):
    s = Settings.from_env()
    s.task_name = "intrusion"
    r = ModelRegistry(s, logging.getLogger("t"))
    r._pick_device = Mock()
    r._load_yolo = Mock(return_value=(SimpleNamespace(names={0: "motorcycle"}), "fake"))
    r._load_trocr = Mock()
    r.load([])
    assert r._load_yolo.call_count == 0
    r.ensure_tasks(["intrusion", "license_plate"])
    assert r._load_yolo.call_count == 2 and r._load_trocr.call_count == 1
    r.ensure_tasks(["license_plate"])
    assert r._load_yolo.call_count == 2


def test_detector_metadata_ids_and_missing_person(monkeypatch):
    r = ModelRegistry(Settings.from_env(), logging.getLogger("t"))
    r.person_model = SimpleNamespace(names={7: "person", 19: "motorcycle"})
    r.person_names = r._read_names(r.person_model)
    session = r.new_detection_session()
    assert session.model is r.person_model
    r.person_names = {1: "car"}
    with pytest.raises(ValueError, match="person"):
        r.new_detection_session()


def test_latest_frame_drops_stale_and_skips_old_sequences(monkeypatch):
    worker = CameraWorker.__new__(CameraWorker)
    worker.buffer = LatestFrame()
    worker.settings = SimpleNamespace(max_frame_age_seconds=1.)
    worker._last_processed_seq = -1
    worker.skipped_frames = worker.stale_frames = 0
    worker._process_frame = Mock()
    frame = np.zeros((10,10,3), np.uint8)
    for _ in range(5):
        worker.buffer.set(frame, 100)
    worker.tick(100)
    assert worker.skipped_frames == 4 and worker._process_frame.call_count == 1
    worker.tick(101)
    assert worker._process_frame.call_count == 1
    worker.buffer.set(frame, 100)
    worker.buffer._monotonic_timestamp -= 2
    worker.tick(102)
    assert worker.stale_frames == 1 and worker._process_frame.call_count == 1
    worker._stopped = True
    worker.buffer.set(frame, 100)
    worker.tick(103)
    assert worker._process_frame.call_count == 1


def test_license_plate_tracking_and_finalization_contract():
    from ultralytics.engine.results import Results
    frame = np.zeros((200,200,3), np.uint8)
    result = Results(frame, path="x", names={0: "motorcycle"},
                     boxes=np.array([[10,10,150,150,1,.9,0]], np.float32))
    registry = SimpleNamespace(vehicle_model=object(), plate_model=None, ocr_loaded=False,
                               vehicle_names={0: "motorcycle"}, plate_names={},
                               yolo_predict_kwargs=lambda: {},
                               new_vehicle_session=lambda: SimpleNamespace(track=lambda *a, **k: result))
    task = LicensePlateTask(registry, Settings.from_env(), logging.getLogger("t"))
    task.load()
    assert task.process(frame)["vehicles"][0]["track_id"] == 1
    assert task.process(frame)["finalized_plates"] == []


def test_event_creates_evidence_with_camera_attribution(monkeypatch):
    from app.core import camera_worker as cw
    w = CameraWorker.__new__(CameraWorker)
    w.settings = SimpleNamespace()
    w.task = SimpleNamespace(event_fields=lambda r: {"confidence": .9}, event_images=lambda f,r: (f,None),
                             db_record=lambda *a: None, event_type="INTRUSION", supports_evidence_session=True)
    w.camera_id, w.stream_id, w.task_name, w.name = "camera-a", "stream-a", "intrusion", "A"
    w.runtime = _cfg()
    w.storage, w.db, w.logger, w._session = Mock(), None, logging.getLogger("t"), None
    w.events_written = 0
    push = Mock(return_value="backend-event")
    monkeypatch.setattr(cw.monitoring_api, "push_event", push)
    session = Mock()
    monkeypatch.setattr(cw, "EvidenceSession", Mock(return_value=session))
    frame = np.zeros((10,10,3), np.uint8)
    w._emit_event({}, frame, frame)
    assert push.call_args.kwargs["camera_id"] == "camera-a"
    assert push.call_args.kwargs["event_type"] == "INTRUSION"
    assert w.storage.save_image.call_count == 2 and w.events_written == 1
    assert session.start.call_count == 1
    w._emit_event({}, frame, frame)
    assert session.finish.call_count == 1  # finalize previous recorder, never orphan


def test_capture_recovers_disconnect_without_stale_queue():
    from app.core.capture import CaptureThread
    source = Mock(is_open=True)
    frames = iter([None, np.zeros((2,2,3), np.uint8)])
    capture = CaptureThread(source, LatestFrame(), logging.getLogger("t"), max_read_failures=1)
    def read():
        frame = next(frames)
        if frame is not None:
            capture.stop()
        return frame
    source.read.side_effect = read
    capture.run()
    assert capture.reconnects == 1 and capture.frames_captured == 1
    assert source.close.call_count == 1


def test_invalid_live_policy_keeps_worker_and_other_cameras(monkeypatch):
    mgr = _mgr(monkeypatch)
    mgr._reconcile([_cfg(cid="a"), _cfg(cid="b")])
    original = dict(mgr.workers)
    mgr.workers["a"].update_runtime = Mock(side_effect=FileNotFoundError("optional checkpoint"))
    changed = _cfg(cid="a")
    changed.modules[0].config["riderAware"] = True
    mgr._reconcile([changed, _cfg(cid="b")])
    assert mgr.workers == original
    assert "optional checkpoint" in mgr._last_config_error


def test_optional_checkpoint_failure_preserves_working_task():
    from test_intrusion_task import _make_task
    task = _make_task()
    previous = task.config, task.tracker, task._pose_session
    task.registry.new_detection_session = Mock(side_effect=FileNotFoundError("missing"))
    with pytest.raises(FileNotFoundError):
        task.configure({"sensitivityProfile": "HIGH"})
    assert (task.config, task.tracker, task._pose_session) == previous


def test_disabled_modules_do_not_fall_back_to_loading_intrusion(monkeypatch):
    mgr = _mgr(monkeypatch)
    mgr._reconcile([_cfg(cid="a"), _cfg(cid="b")])
    other = mgr.workers["b"]
    disabled = _cfg(cid="a")
    disabled.modules[0].enabled = False
    mgr._reconcile([disabled, _cfg(cid="b")])
    assert list(mgr.workers) == ["b"] and mgr.workers["b"] is other
