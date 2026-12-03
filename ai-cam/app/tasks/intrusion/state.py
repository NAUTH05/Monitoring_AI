"""Per-track intrusion state machine.

An INTRUSION event is *not* produced on every frame a person is inside the
ROI. Instead each ByteTrack track id carries a small state machine::

    OUTSIDE ──enter──▶ ENTERING ──confirmed──▶ INSIDE ──left──▶ EXITED
                          ▲                                     │
                          └────────────── re-enter ─────────────┘

* ``ENTERING`` must survive ``min_inside_frames`` consecutive processed frames
  AND ``intrusion_dwell_ms`` of wall-clock dwell before it is promoted to
  ``INSIDE`` and a single event is emitted.
* While the track stays ``INSIDE`` no further event is emitted (one event per
  entry episode).
* The track is re-armed only after it has been outside for ``roi_exit_frames``
  consecutive frames (``EXITED``), so a person who steps out and back in fires
  again.
* ``event_cooldown_ms`` is an additional guard against rapid re-fires on the
  same track.

The single boolean fed in per track indicates spatial ROI contact;
this state machine is independent of how spatial contact is measured.

This module is pure Python (no numpy/cv2/models) so it is fully unit-testable.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Optional
import math


class TrackState(str, Enum):
    OUTSIDE = "OUTSIDE"
    ENTERING = "ENTERING"
    INSIDE = "INSIDE"
    EXITED = "EXITED"


@dataclass
class IntrusionConfig:
    """Runtime thresholds — all configurable, no magic constants in the task."""

    person_conf: float = 0.35
    #: Bbox policy; legacy cameras retain pose contact unless opted in.
    overlap_threshold: float = 0.15
    min_inside_frames: int = 3
    intrusion_dwell_ms: int = 1000
    event_cooldown_ms: int = 5000
    roi_exit_frames: int = 5
    track_lost_frames: int = 30
    profile: str = "LEGACY"
    spatial_mode: str = "pose"
    rider_aware: bool = False
    fast_entry: bool = False
    fast_min_conf: float = 0.6
    fast_dwell_ms: int = 200
    observation_gap_ms: int = 1500
    association_gap_frames: int = 2
    debug_overlay: bool = True
    motion_entry: bool = False

    def __post_init__(self) -> None:
        # Keep the overlap threshold inside [0.0, 1.0] no matter how it was supplied.
        self.overlap_threshold = min(1.0, max(0.0, float(self.overlap_threshold)))

    @classmethod
    def from_settings(cls, settings) -> "IntrusionConfig":
        return cls(
            person_conf=float(settings.person_conf),
            overlap_threshold=float(getattr(settings, "overlap_threshold", 0.15)),
            min_inside_frames=int(settings.min_inside_frames),
            intrusion_dwell_ms=int(settings.intrusion_dwell_ms),
            event_cooldown_ms=int(settings.event_cooldown_ms),
            roi_exit_frames=int(settings.roi_exit_frames),
            track_lost_frames=int(settings.track_lost_frames),
            rider_aware=bool(getattr(settings, "intrusion_rider_aware", False)),
            debug_overlay=bool(getattr(settings, "intrusion_debug_overlay", True)),
        )

    @classmethod
    def for_camera(cls, settings, options=None):
        options = options or {}
        cfg = cls.from_settings(settings)
        profile = str(options.get("sensitivityProfile") or getattr(settings, "intrusion_profile", "") or "LEGACY").upper()
        if profile not in {"LEGACY", "NORMAL", "HIGH", "CUSTOM"}:
            raise ValueError(f"Unknown intrusion sensitivityProfile: {profile}")
        cfg.profile = profile
        cfg.spatial_mode = "pose" if profile == "LEGACY" else "bbox"
        if profile == "HIGH":
            cfg.observation_gap_ms = 600
            explicit = getattr(settings, "intrusion_explicit_fields", ())
            for key, value in dict(person_conf=.28, overlap_threshold=.10, min_inside_frames=2,
                                   intrusion_dwell_ms=300).items():
                if key not in explicit:
                    setattr(cfg, key, value)
            cfg.fast_entry = True
            cfg.motion_entry = True
        fields = {"personConfidence": ("person_conf", .01, 1.), "roiOverlapThreshold": ("overlap_threshold", .001, 1.),
                  "minInsideFrames": ("min_inside_frames", 1, 1000), "dwellMs": ("intrusion_dwell_ms", 0, 60000),
                  "fastDwellMs": ("fast_dwell_ms", 0, 1000), "fastMinConfidence": ("fast_min_conf", .5, 1.)}
        for key, (attr, lo, hi) in fields.items():
            if key in options:
                value = float(options[key])
                if not math.isfinite(value) or not lo <= value <= hi:
                    raise ValueError(f"Invalid intrusion {key}")
                setattr(cfg, attr, int(value) if isinstance(getattr(cfg, attr), int) else value)
        for key, attr in {"riderAware": "rider_aware", "fastEntry": "fast_entry", "debugOverlay": "debug_overlay", "motionEntry": "motion_entry"}.items():
            if key in options:
                if not isinstance(options[key], bool):
                    raise ValueError(f"{key} must be boolean")
                setattr(cfg, attr, options[key])
        # Rider detection uses boxes from one compatible detector.
        if cfg.rider_aware:
            cfg.spatial_mode = "bbox"
        return cfg


@dataclass
class Decision:
    """Outcome of a state-machine update for a single track on one frame."""

    emit: bool
    state: TrackState
    inside_frames: int = 0
    inside_ms: float = 0.0
    reason: str = ""


@dataclass
class _TrackRecord:
    state: TrackState = TrackState.OUTSIDE
    inside_frames: int = 0
    outside_frames: int = 0
    first_inside_ms: Optional[float] = None
    last_event_ms: Optional[float] = None
    last_seen_frame: int = 0
    armed: bool = True
    total_events: int = 0
    #: Monotonic (frame-index based) timestamp of the most recent confirmation.
    confirmed_frame: Optional[int] = None
    last_seen_ms: Optional[float] = None
    reliable_frames: int = 0
    first_reliable_ms: Optional[float] = None


class IntrusionTracker:
    """Holds the per-track state and decides when an event should fire."""

    def __init__(self, config: IntrusionConfig) -> None:
        self.config = config
        self._tracks: Dict[int, _TrackRecord] = {}

    # ── public API ────────────────────────────────────────────────────────
    def tick(
        self,
        frame_index: int,
        now_ms: float,
        observations: Dict[int, bool],
        reliable_ids=None,
    ) -> Dict[int, Decision]:
        """Advance every observed track by one frame.

        ``observations`` maps ``track_id -> inside_roi``, where ``inside_roi`` is
        knee/ankle contact on or inside the ROI. Returns ``track_id -> Decision`` for observed tracks
        only. Stale tracks (not seen for ``track_lost_frames``) are pruned.
        """
        decisions: Dict[int, Decision] = {}
        for track_id, inside in observations.items():
            rec = self._tracks.get(track_id)
            if rec is None:
                rec = _TrackRecord()
                self._tracks[track_id] = rec
            if rec.last_seen_ms is not None and (now_ms - rec.last_seen_ms > self.config.observation_gap_ms
                    or frame_index - rec.last_seen_frame > self.config.association_gap_frames + 1):
                rec.inside_frames = rec.reliable_frames = 0
                rec.first_inside_ms = rec.first_reliable_ms = None
                if rec.state == TrackState.ENTERING:
                    rec.state = TrackState.OUTSIDE
            rec.last_seen_ms = now_ms
            rec.last_seen_frame = frame_index
            decisions[track_id] = self._advance(rec, inside, now_ms, frame_index,
                                               track_id in (reliable_ids or set()))

        self._prune(frame_index)
        return decisions

    def state_of(self, track_id: int) -> Optional[TrackState]:
        rec = self._tracks.get(track_id)
        return rec.state if rec else None

    def active_track_ids(self) -> list:
        return list(self._tracks.keys())

    def reset(self) -> None:
        self._tracks.clear()

    # ── internals ─────────────────────────────────────────────────────────
    def _advance(
        self, rec: _TrackRecord, inside: bool, now_ms: float, frame_index: int, reliable=False
    ) -> Decision:
        cfg = self.config

        if inside:
            if reliable:
                if not rec.reliable_frames:
                    rec.first_reliable_ms = now_ms
                rec.reliable_frames += 1
            else:
                rec.reliable_frames = 0
                rec.first_reliable_ms = None
            rec.inside_frames += 1
            rec.outside_frames = 0

            if rec.state in (TrackState.OUTSIDE, TrackState.EXITED):
                rec.state = TrackState.ENTERING
                rec.first_inside_ms = now_ms

            if rec.state == TrackState.ENTERING:
                frames_ok = rec.inside_frames >= max(1, cfg.min_inside_frames)
                base_ms = rec.first_inside_ms if rec.first_inside_ms is not None else now_ms
                dwell_ok = (now_ms - base_ms) >= max(0, cfg.intrusion_dwell_ms)
                fast_ok = (cfg.fast_entry and rec.reliable_frames >= 2 and rec.first_reliable_ms is not None
                           and now_ms - rec.first_reliable_ms >= cfg.fast_dwell_ms)
                if (frames_ok and dwell_ok) or fast_ok:
                    rec.state = TrackState.INSIDE
                    rec.confirmed_frame = frame_index
                    if rec.armed and self._cooldown_ok(rec, now_ms):
                        rec.last_event_ms = now_ms
                        rec.armed = False
                        rec.total_events += 1
                        return self._decision(rec, emit=True, now_ms=now_ms)
            # If cooldown blocked the initial confirmation, retry while visible.
            if rec.state == TrackState.INSIDE and rec.armed and self._cooldown_ok(rec, now_ms):
                rec.last_event_ms, rec.armed = now_ms, False
                rec.total_events += 1
                return self._decision(rec, emit=True, now_ms=now_ms)
        else:
            rec.reliable_frames = 0
            rec.first_reliable_ms = None
            rec.outside_frames += 1
            rec.inside_frames = 0
            # Dwell must not span observations explicitly outside the ROI.
            if rec.state == TrackState.ENTERING:
                rec.state = TrackState.OUTSIDE
                rec.first_inside_ms = None
            if rec.state in (TrackState.INSIDE, TrackState.ENTERING):
                if rec.outside_frames >= max(1, cfg.roi_exit_frames):
                    rec.state = TrackState.EXITED
                    rec.armed = True  # ready to fire again on the next entry
                    rec.first_inside_ms = None

        return self._decision(rec, emit=False, now_ms=now_ms)

    def _cooldown_ok(self, rec: _TrackRecord, now_ms: float) -> bool:
        if rec.last_event_ms is None:
            return True
        return (now_ms - rec.last_event_ms) >= max(0, self.config.event_cooldown_ms)

    def _decision(self, rec: _TrackRecord, emit: bool, now_ms: float) -> Decision:
        inside_ms = 0.0
        if rec.first_inside_ms is not None:
            inside_ms = max(0.0, now_ms - rec.first_inside_ms)
        return Decision(
            emit=emit,
            state=rec.state,
            inside_frames=rec.inside_frames,
            inside_ms=inside_ms,
            reason=("CONFIRMED" if emit else "OUTSIDE_ROI" if not rec.inside_frames else
                    "EVENT_COOLDOWN" if rec.armed and rec.state == TrackState.INSIDE else
                    "EPISODE_ACTIVE" if rec.state == TrackState.INSIDE else
                    "INSUFFICIENT_OBSERVATIONS" if rec.inside_frames < self.config.min_inside_frames else "DWELL_NOT_MET"),
        )

    def _prune(self, frame_index: int) -> None:
        limit = max(1, self.config.track_lost_frames)
        stale = [
            tid
            for tid, rec in self._tracks.items()
            if frame_index - rec.last_seen_frame > limit
        ]
        for tid in stale:
            self._tracks.pop(tid, None)
