"""Person-first intrusion with compatible pose and opt-in rider/box policies."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from ...config import Settings
from ..base import BaseTask
from .geometry import (
    RoiMaskCache,
    clamp_box,
    lower_body_contacts,
    normalize_polygon,
    polygon_to_pixel,
)
from .state import IntrusionConfig, IntrusionTracker, TrackState
from .association import EntryMotion, RiderAssociator, TrackContinuity

# BGR colours
_COLOR_NEUTRAL = (170, 170, 170)   # person outside the ROI
_COLOR_ENTERING = (0, 165, 255)    # person inside ROI, not yet confirmed
_COLOR_INTRUSION = (0, 0, 255)     # confirmed intrusion
_COLOR_ROI = (255, 0, 255)         # ROI outline


class IntrusionTask(BaseTask):
    name = "intrusion"
    event_type = "INTRUSION"
    #: One episode = one event with a growing evidence collection.
    supports_evidence_session = True
    description = (
        "Shared YOLO + camera tracking -> person/rider ROI contact -> per-track "
        "debounce/dwell -> one INTRUSION event per entry."
    )

    def __init__(
        self,
        registry: Any,
        settings: Settings,
        logger: logging.Logger,
        roi_provider: Any = None,
    ) -> None:
        self.registry = registry
        self.settings = settings
        self.logger = logger
        self.roi_provider = roi_provider
        self.config = IntrusionConfig.from_settings(settings)
        self.tracker = IntrusionTracker(self.config)
        # Caches ONE rasterized ROI mask, rebuilt only when the ROI polygon or
        # the decoded frame size changes (never per person / per frame).
        self._roi_mask = RoiMaskCache()

        self._frame_idx = 0
        self._pose_session = None
        self._keypoint_conf = float(getattr(settings, "pose_keypoint_conf", 0.5))
        self._pending_event_image: Optional[np.ndarray] = None
        raw_roi = getattr(settings, "roi_polygon_inline", None)
        if isinstance(raw_roi, str):
            import json
            raw_roi = json.loads(raw_roi)
        self._static_roi = normalize_polygon(raw_roi)
        self._class_names = {0: "person"}
        self._diagnostics = {}
        self._uncertain = []
        self._last_observed_ms = {}
        self.configure({})

    def configure(self, options) -> None:
        config = IntrusionConfig.for_camera(self.settings, options)
        if config == self.config and hasattr(self, "_continuity"):
            return
        old_mode = self.config.spatial_mode
        # Load/validate before replacing a working policy. A missing optional
        # checkpoint must leave this camera and all other workers running.
        next_session = None
        if self._pose_session is not None and old_mode != config.spatial_mode:
            next_session = (self.registry.new_pose_session() if config.spatial_mode == "pose"
                            else self.registry.new_detection_session())
        self.config = config
        self.tracker = IntrusionTracker(config)
        self._continuity = TrackContinuity(config.observation_gap_ms, config.association_gap_frames)
        self._riders = RiderAssociator(config.observation_gap_ms, config.association_gap_frames)
        self._entry_motion = EntryMotion()
        self._last_observed_ms = {}
        if next_session is not None:
            self._pose_session = next_session
            self._read_classes()

    # ── lifecycle ─────────────────────────────────────────────────────────
    def load(self) -> None:
        self._pose_session = (self.registry.new_pose_session() if self.config.spatial_mode == "pose"
                              else self.registry.new_detection_session())
        self._read_classes()
        self.logger.info(
            "IntrusionTask ready | spatial=%s rider=%s | keypoint_conf=%.2f "
            "min_inside_frames=%d dwell_ms=%d",
            self.config.spatial_mode, self.config.rider_aware, self._keypoint_conf,
            self.config.min_inside_frames, self.config.intrusion_dwell_ms,
        )

    def _read_classes(self):
        model = getattr(self._pose_session, "model", None)
        names = getattr(model, "names", self._class_names)
        self._class_names = ({int(k): str(v).lower() for k, v in names.items()} if isinstance(names, dict)
                             else {i: str(v).lower() for i, v in enumerate(names)})
        self._person_class = next((k for k, v in self._class_names.items() if v == "person"), None)
        if self._person_class is None:
            raise ValueError("Intrusion detector has no person class")
        self._vehicle_classes = [k for k, v in self._class_names.items() if v in {"motorcycle", "bicycle"}]
        if self.config.rider_aware and not self._vehicle_classes:
            self.logger.warning("Rider association unavailable: detector has no motorcycle/bicycle classes; person-only fallback")

    # ── inference ─────────────────────────────────────────────────────────
    def process(self, frame: np.ndarray, context: Optional[dict] = None) -> dict:
        self._pending_event_image = None
        empty = {
            "detections": [], "violation": False, "new_violations": [],
            "roi": [], "count": 0, "reason": "",
        }
        if frame is None or frame.size == 0:
            return {**empty, "reason": "empty frame"}
        if self._pose_session is None:
            return {**empty, "reason": "pose model unavailable"}

        self._frame_idx += 1
        h, w = frame.shape[:2]

        roi_norm = self._current_roi()
        # Update the cached ROI mask (rebuilt only when ROI / frame size changes).
        self._roi_mask.set_polygon(roi_norm)

        roi_px = polygon_to_pixel(roi_norm, w, h) if roi_norm else None
        try:
            results = self._pose_session.track(
                frame,
                conf=self.config.person_conf,
                classes=[self._person_class] + (self._vehicle_classes if self.config.rider_aware else []),
                **self.registry.yolo_predict_kwargs(),
            )
        except Exception as exc:
            self.logger.exception("Pose tracking failed: %s", exc)
            return {**empty, "reason": f"tracking error: {exc}"}

        detections: List[dict] = []
        vehicles: List[dict] = []
        low_confidence = 0
        observations: Dict[int, bool] = {}
        now_ms = float((context or {}).get("observed_at_ms", time.monotonic() * 1000.0))

        if results.boxes is not None and results.boxes.id is not None:
            boxes = results.boxes.xyxy.tolist()
            track_ids = results.boxes.id.tolist()
            confs = results.boxes.conf.tolist()
            classes = results.boxes.cls.tolist() if getattr(results.boxes, "cls", None) is not None else [self._person_class]*len(boxes)

            keypoints = getattr(results, "keypoints", None)
            poses = keypoints.data.tolist() if keypoints is not None else []
            for index, (box, track_id, conf, cls) in enumerate(zip(boxes, track_ids, confs, classes)):
                if not all(np.isfinite(v) for v in [*box, track_id, conf, cls]):
                    continue
                if conf < self.config.person_conf:
                    if int(cls) == self._person_class:
                        low_confidence += 1
                    continue
                clean = clamp_box(box, w, h)
                if clean is None:
                    continue
                if int(cls) != self._person_class:
                    if int(cls) in self._vehicle_classes:
                        vehicles.append({"trackId": int(track_id), "box": list(clean), "confidence": float(conf),
                                         "className": self._class_names[int(cls)]})
                    continue
                overlap = self._roi_mask.overlap_ratio(clean, w, h)
                contacts = lower_body_contacts(
                    poses[index] if index < len(poses) else None,
                    roi_px, w, h, self._keypoint_conf,
                )
                inside = (any(point["insideRoi"] for point in contacts) if self.config.spatial_mode == "pose"
                          else overlap > 0 and overlap >= self.config.overlap_threshold)
                detections.append(
                    {
                        "trackId": int(track_id),
                        "box": [int(v) for v in clean],
                        "confidence": float(conf),
                        "roiOverlap": round(float(overlap), 3),
                        "insideRoi": bool(inside),
                        "contactPoints": contacts,
                        "contactMode": "knee_or_ankle" if self.config.spatial_mode == "pose" else "bbox_overlap",
                        "detectionSubtype": "PERSON",
                    }
                )

        self._continuity.resolve(detections, now_ms, self._frame_idx)
        moving_ids = self._entry_motion.update(detections, now_ms)
        associations, self._uncertain = self._riders.update(detections, vehicles, now_ms, self._frame_idx)
        reliable = set()
        for det in detections:
            pair = associations.get(det["trackId"])
            if self.config.rider_aware:
                det["riderAssociationReason"] = "ASSOCIATED" if pair else "NO_RIDER_ASSOCIATION"
            if pair:
                vehicle = pair["vehicle"]
                x1, y1, x2, y2 = vehicle["box"]
                # Conservative central vehicle footprint, only with a visible,
                # motion-verified human pair. Never promotes a vehicle alone.
                footprint = [x1+.15*(x2-x1), y1+.15*(y2-y1), x2-.15*(x2-x1), y2-.1*(y2-y1)]
                vehicle_overlap = self._roi_mask.overlap_ratio(footprint, w, h)
                det.update(detectionSubtype="MOTORCYCLE_RIDER" if vehicle["className"] == "motorcycle" else "BICYCLE_RIDER",
                           vehicleTrackId=vehicle["trackId"], vehicleBox=vehicle["box"],
                           vehicleConfidence=vehicle["confidence"], associationScore=pair["score"],
                           vehicleRoiOverlap=vehicle_overlap)
                if vehicle_overlap > 0 and vehicle_overlap >= self.config.overlap_threshold:
                    det["insideRoi"] = True
                    det["contactMode"] = "rider_footprint"
            motion_ok = (not self.config.motion_entry or det["trackId"] in moving_ids
                         or self.tracker.state_of(det["trackId"]) == TrackState.INSIDE)
            det["entryMotionVerified"] = det["trackId"] in moving_ids
            observations[det["trackId"]] = det["insideRoi"] and motion_ok
            det["entryMotionRequired"] = det["insideRoi"] and not motion_ok
            if det["confidence"] >= self.config.fast_min_conf and observations[det["trackId"]]:
                if det["contactMode"] != "rider_footprint" or (det["vehicleConfidence"] >= .5 and det["associationScore"] >= .7):
                    reliable.add(det["trackId"])
            self._last_observed_ms[det["trackId"]] = now_ms
        decisions = self.tracker.tick(self._frame_idx, now_ms, observations, reliable)
        self._last_observed_ms = {k: v for k, v in self._last_observed_ms.items()
                                  if now_ms-v <= self.config.observation_gap_ms}

        for det in detections:
            decision = decisions.get(det["trackId"])
            det["state"] = decision.state.value if decision else TrackState.OUTSIDE.value
            det["insideMs"] = round(decision.inside_ms, 1) if decision else 0.0
            det["confirmationReason"] = ("INSUFFICIENT_ENTRY_MOTION" if det["entryMotionRequired"] else
                                          decision.reason if decision else "TRACK_LOST")

        new_violations = [
            det for det in detections if decisions.get(det["trackId"], None) and
            decisions[det["trackId"]].emit
        ]

        reasons = {}
        for det in detections:
            code = det["confirmationReason"]
            reasons[code] = reasons.get(code, 0) + 1
        if not detections:
            reasons["NO_PERSON_DETECTED"] = 1
        if low_confidence:
            reasons["LOW_PERSON_CONFIDENCE"] = low_confidence
        self._diagnostics = {**getattr(self._pose_session, "last_diagnostics", {}),
                             "valid_tracked_persons": len(detections), "motorcycle_detections": sum(v["className"] == "motorcycle" for v in vehicles),
                             "bicycle_detections": sum(v["className"] == "bicycle" for v in vehicles),
                             "rider_associations": len(associations), "roi_candidates": sum(observations.values()),
                             "confirmed_intrusions": len(new_violations), "rejection_reasons": reasons,
                             "rejected_candidates": sum(d["confirmationReason"] not in {"CONFIRMED", "EPISODE_ACTIVE"} for d in detections)}
        return {
            "detections": detections,
            "violation": bool(new_violations),
            "new_violations": new_violations,
            "roi": [{"x": x, "y": y} for x, y in (roi_norm or [])],
            "count": len(detections),
            "reason": "",
            "vehicles": vehicles,
            "uncertain_riders": self._uncertain,
            "diagnostics": self._diagnostics,
            "session_active": any(self.tracker.state_of(k) == TrackState.INSIDE for k in self._last_observed_ms),
        }

    # ── annotation ────────────────────────────────────────────────────────
    def annotate(self, frame: np.ndarray, result: dict) -> np.ndarray:
        out = frame.copy()
        if not self.config.debug_overlay:
            return out
        h, w = out.shape[:2]

        roi = normalize_polygon(result.get("roi"))
        roi_px = polygon_to_pixel(roi, w, h) if roi else None
        if roi_px is not None:
            cv2.polylines(out, [roi_px.astype(np.int32)], True, _COLOR_ROI, 2, cv2.LINE_AA)

        violation_ids = {d["trackId"] for d in result.get("new_violations", [])}

        for det in result.get("detections", []):
            x1, y1, x2, y2 = det["box"]
            state = det.get("state", TrackState.OUTSIDE.value)
            if det["trackId"] in violation_ids or state == TrackState.INSIDE.value:
                color, tag = _COLOR_INTRUSION, "INTRUSION"
            elif det["insideRoi"]:
                color, tag = _COLOR_ENTERING, "ENTERING"
            else:
                color, tag = _COLOR_NEUTRAL, ""

            cv2.rectangle(out, (x1, y1), (x2, y2), color, 2)
            for point in det.get("contactPoints", []):
                cv2.circle(out, (round(point["x"]), round(point["y"])), 5,
                           _COLOR_INTRUSION if point["insideRoi"] else _COLOR_NEUTRAL, -1)
            # Mark the actual joints used by the contact rule.
            label = (
                f"ID {det['trackId']}  {det['confidence']:.0%}"
                f" | {det.get('contactMode', '')} {'IN' if det['insideRoi'] else 'OUT'}"
                f" {det.get('roiOverlap', 0):.0%}"
            )
            if tag:
                label = f"{tag}  {label}"
            _put_label(out, label, x1, y1, color)
            if "vehicleBox" in det:
                vx1, vy1, vx2, vy2 = det["vehicleBox"]
                cv2.rectangle(out, (vx1, vy1), (vx2, vy2), _COLOR_ENTERING, 1)
                cv2.line(out, ((x1+x2)//2, (y1+y2)//2), ((vx1+vx2)//2, (vy1+vy2)//2), color, 1)

        if result.get("new_violations"):
            _put_banner(out, "INTRUSION DETECTED", _COLOR_INTRUSION)
        return out

    # ── event hooks ───────────────────────────────────────────────────────
    def is_event(self, result: dict) -> bool:
        return bool(result.get("new_violations"))

    def session_active(self, result: dict) -> bool:
        """Episode ongoing while ANY confirmed track is still INSIDE the ROI.

        Drives the evidence session: snapshots continue and the recording keeps
        running until the last violating track has left (then post-roll).
        """
        return result.get("session_active", False) or any(
            det.get("state") == TrackState.INSIDE.value
            for det in result.get("detections", [])
        )

    def event_fields(self, result: dict) -> Optional[dict]:
        violations = result.get("new_violations")
        if not violations:
            return None
        det = violations[0]
        return {
            "confidence": float(det.get("confidence", 0.0)),
            "track_id": det.get("trackId"),
            "roi_overlap": det.get("roiOverlap"),
            "roi_points": len(result.get("roi", [])),
            "contact_mode": det.get("contactMode"),
            "contact_points": det.get("contactPoints", []),
            "detection_subtype": det.get("detectionSubtype"),
            "person_confidence": det.get("confidence"),
            **{k: det[k] for k in ("vehicleConfidence", "associationScore", "vehicleRoiOverlap", "vehicleTrackId") if k in det},
        }

    def event_images(
        self, frame: np.ndarray, result: dict
    ) -> Optional[Tuple[np.ndarray, Optional[np.ndarray]]]:
        """Evidence image = the full annotated frame (ROI + violating bbox)."""
        annotated = self.annotate(frame, result)
        self._pending_event_image = annotated
        return annotated, None

    def db_record(
        self, fields: dict, image_key: str, thumbnail_key: Optional[str]
    ) -> Optional[dict]:
        """Generic AI-Cam DB row (plate columns stay NULL, so the license-plate
        page — which filters ``plate_text IS NOT NULL`` — is unaffected)."""
        return {
            "result": {
                **fields,
                "task": self.name,
                "event_type": self.event_type,
                "track_id": fields.get("track_id"),
                "roi_overlap": fields.get("roi_overlap"),
                "contact_mode": fields.get("contact_mode"),
                "contact_points": fields.get("contact_points"),
                "confidence": fields.get("confidence"),
                "image_key": image_key,
                "thumbnail_key": thumbnail_key,
            },
            "plate_text": None,
            "vehicle_type": None,
            "plate_color": None,
            "confidence": fields.get("confidence"),
            "image_path": image_key,
            "thumbnail_path": thumbnail_key,
        }

    # ── helpers ───────────────────────────────────────────────────────────
    def _current_roi(self):
        raw = None
        if self.roi_provider is not None:
            raw = self.roi_provider.current()
            return normalize_polygon(raw)
        return self._static_roi

    def status_extra(self) -> dict:
        return {
            "roi": self._current_roi(),
            "roi_source": self.roi_provider.describe() if self.roi_provider else None,
            "contact_mode": self.config.spatial_mode,
            "sensitivity_profile": self.config.profile,
            "rider_aware": self.config.rider_aware,
            "rider_supported": bool(getattr(self, "_vehicle_classes", [])),
            "diagnostics": self._diagnostics,
            "uncertain_riders": self._uncertain,
            "keypoint_conf": self._keypoint_conf,
            "active_tracks": len(self.tracker.active_track_ids()),
        }


def _put_label(
    frame: np.ndarray,
    text: str,
    x: int,
    y: int,
    color: Tuple[int, int, int],
    font_scale: float = 0.6,
) -> None:
    if not text:
        return
    y = max(16, y)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 2)
    cv2.rectangle(frame, (x, y - th - 6), (x + tw + 4, y + 2), (0, 0, 0), -1)
    cv2.putText(frame, text, (x + 2, y - 2), cv2.FONT_HERSHEY_SIMPLEX, font_scale, color, 2)


def _put_banner(frame: np.ndarray, text: str, color: Tuple[int, int, int]) -> None:
    h, w = frame.shape[:2]
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 1.0, 3)
    x = max(8, (w - tw) // 2)
    y = th + 16
    cv2.rectangle(frame, (x - 8, y - th - 12), (x + tw + 8, y + 8), (0, 0, 0), -1)
    cv2.putText(frame, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 3)
