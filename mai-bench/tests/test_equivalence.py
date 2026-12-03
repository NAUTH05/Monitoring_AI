"""Kiểm chứng bản sao FSM và hình học của mai-bench khớp TUYỆT ĐỐI với code AI-Cam.

python -m pytest tests -q --repo ../Monitoring_AI   (hoặc đặt biến MAI_REPO)
"""
import importlib.util
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mai_bench.fsm import FsmParams, Roi, Tracker, _load_repo_state, repo_tracker  # noqa: E402

REPO = os.getenv("MAI_REPO", str(Path(__file__).resolve().parents[2]))
assert (Path(REPO)/"ai-cam").is_dir(), "Required repo missing: compatibility cannot be skipped"


def _scenarios(seed, n_tracks=6, n_frames=600, f=5.0, jitter=True):
    rng = np.random.default_rng(seed)
    t, k = 0.0, 0
    for k in range(1, n_frames + 1):
        t += 1000.0 / f * (rng.uniform(0.6, 1.8) if jitter else 1.0)
        obs = {}
        for tid in range(n_tracks):
            if rng.random() < 0.85:          # track có mặt
                obs[tid + 100 * (k // 200)] = bool(rng.random() < [0.05, 0.3, 0.6, 0.9, 0.97, 0.5][tid % 6])
        yield k, t, obs


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("prm", [dict(), dict(min_inside_frames=1, intrusion_dwell_ms=0),
                                 dict(min_inside_frames=6, intrusion_dwell_ms=950, roi_exit_frames=2),
                                 dict(event_cooldown_ms=0, track_lost_frames=3)])
def test_fsm_matches_repo(seed, prm):
    IC, IT = _load_repo_state(REPO)
    p = FsmParams(**prm)
    real = IT(IC(overlap_threshold=p.overlap_threshold, min_inside_frames=p.min_inside_frames,
                 intrusion_dwell_ms=p.intrusion_dwell_ms, event_cooldown_ms=p.event_cooldown_ms,
                 roi_exit_frames=p.roi_exit_frames, track_lost_frames=p.track_lost_frames))
    # Test the true-state adapter, not the historical manuscript implementation.
    mine = repo_tracker(REPO,p)
    n_emit = 0
    for k, t, obs in _scenarios(seed):
        a = {tid for tid, d in real.tick(k, t, obs).items() if d.emit}
        b = mine.tick(k, t, obs)
        assert a == b, (k, t, a, b)
        for tid in real._tracks:
            assert mine.real.state_of(tid)==real.state_of(tid)
        assert mine.real.active_track_ids()==real.active_track_ids()
        n_emit += len(a)
    assert n_emit > 0


def test_geometry_matches_repo():
    spec = importlib.util.spec_from_file_location("g", Path(REPO) / "ai-cam/app/tasks/intrusion/geometry.py")
    g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
    rng = np.random.default_rng(1)
    poly = [(0.2, 0.3), (0.7, 0.25), (0.85, 0.8), (0.5, 0.6), (0.15, 0.9)]   # đa giác lõm
    W, H = 1280, 720
    roi = Roi(poly, W, H)
    mask = g.build_roi_mask(g.polygon_to_pixel(poly, W, H), W, H)
    px = g.polygon_to_pixel(poly, W, H)
    for _ in range(2000):
        x1, y1 = rng.uniform(-50, W), rng.uniform(-50, H)
        box = (x1, y1, x1 + rng.uniform(5, 300), y1 + rng.uniform(5, 500))
        assert abs(roi.overlap(box) - g.box_roi_overlap_ratio(box, mask, W, H)) < 1e-12
        assert roi.foot_inside(box) == g.point_in_polygon(g.foot_point(box), px)


def test_c3_resets_dwell():
    p = FsmParams(reset_dwell_on_miss=True)
    tr = Tracker(p)
    seq = [1, 1, 0, 1, 1, 1, 1, 1, 1]    # trượt ở khung 3 → C3 tính lại từ khung 4
    emits = [k for k, s in enumerate(seq, 1) if tr.tick(k, (k - 1) * 200.0, {1: bool(s)})]
    assert emits == [9]                  # 6 khung liên tiếp từ khung 4, t = 1,6 s − 0,6 s = 1,0 s
