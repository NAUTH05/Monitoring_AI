"""Bounded visual history. Scores here are geometric scores, not probabilities.

Riders require two visible person/vehicle pairs, seated geometry and matching
nonzero motion. A parked vehicle or a missing person cannot create an event.
"""
from __future__ import annotations

import math
from collections import deque


def center(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def iou(a, b):
    area = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return area / max(1., (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - area)


class EntryMotion:
    """Reject stationary scene hallucinations; use only recent observed boxes.

    Entry needs net displacement >= max(4 pixels, 10% of person height), with
    >=70% directional consistency. Confirmed episodes bypass this entry gate.
    """
    def __init__(self):
        self.history = {}

    def update(self, persons, now_ms):
        self.history = {k: v for k, v in self.history.items() if now_ms-v[-1][0] <= 1000}
        moving = set()
        for person in persons:
            tid, box = person["trackId"], person["box"]
            points = self.history.setdefault(tid, deque(maxlen=16))
            points.append((now_ms, center(box)))
            while len(points) > 1 and now_ms-points[0][0] > 1000:
                points.popleft()
            if len(points) < 2:
                continue
            net = math.dist(points[0][1], points[-1][1])
            path = sum(math.dist(a[1], b[1]) for a, b in zip(points, list(points)[1:]))
            if net >= max(4., .1*(box[3]-box[1])) and net/max(1., path) >= .7:
                moving.add(tid)
        return moving


class TrackContinuity:
    """Recover only unambiguous, nearby missing IDs; never merge visible people."""
    def __init__(self, gap_ms=600, gap_frames=2):
        self.history = {}
        self.gap_ms, self.gap_frames = gap_ms, gap_frames

    def resolve(self, persons, now_ms, frame_index):
        self.history = {k: v for k, v in self.history.items()
                        if now_ms-v["time"] <= self.gap_ms and frame_index-v["frame"] <= self.gap_frames+1}
        raw_ids = {p["trackId"] for p in persons}
        used = set()
        assignments = []
        for person in persons:
            raw = person["trackId"]
            matches = [k for k, v in self.history.items() if v["raw"] == raw]
            if not matches:
                matches = [k for k, v in self.history.items() if v["raw"] not in raw_ids
                           and k not in used and iou(v["box"], person["box"]) >= .45]
                # A competing reappearance makes the recovery ambiguous.
                matches = [k for k in matches if sum(iou(self.history[k]["box"], p["box"]) >= .45
                                                    for p in persons) == 1]
            canonical = matches[0] if len(matches) == 1 and matches[0] not in used else raw
            used.add(canonical)
            assignments.append((canonical, raw, person))
        for canonical, raw, person in assignments:
            person["rawTrackId"] = raw
            person["trackId"] = canonical
            self.history[canonical] = {"raw": raw, "box": person["box"], "time": now_ms, "frame": frame_index}


class RiderAssociator:
    def __init__(self, gap_ms=600, gap_frames=2):
        self.pairs = {}
        self.gap_ms, self.gap_frames = gap_ms, gap_frames

    @staticmethod
    def seated(person, vehicle):
        p, v = person["box"], vehicle["box"]
        vw, vh = v[2]-v[0], v[3]-v[1]
        pc, vc = center(p), center(v)
        if vw <= 0 or vh <= 0:
            return False
        return (abs(pc[0]-vc[0]) <= .45*vw and p[1] < v[1]+.2*vh
                and pc[1] < vc[1] and v[1]-.35*vh <= p[3] <= v[3]+.15*vh
                and .3*vh <= p[3]-p[1] <= 2.5*vh)

    def update(self, persons, vehicles, now_ms, frame_index):
        self.pairs = {k: v for k, v in self.pairs.items()
                      if now_ms-v["time"] <= self.gap_ms and frame_index-v["frame"] <= self.gap_frames+1}
        associations = {}
        for person in persons:
            candidates = [v for v in vehicles if self.seated(person, v)]
            if len(candidates) != 1:
                continue  # Overlapping bikes: do not guess ownership.
            vehicle = candidates[0]
            key = person["trackId"], vehicle["trackId"]
            old = self.pairs.get(key)
            pc, vc = center(person["box"]), center(vehicle["box"])
            score = None
            verified_frame = old.get("verified_frame") if old else None
            verified_time = old.get("verified_time") if old else None
            if old:
                pd = pc[0]-old["pc"][0], pc[1]-old["pc"][1]
                vd = vc[0]-old["vc"][0], vc[1]-old["vc"][1]
                motion = math.hypot(*vd)
                error = math.hypot(pd[0]-vd[0], pd[1]-vd[1])
                if motion >= 2 and error <= max(2., .3*motion):
                    score = max(0., 1. - error / max(2., motion))
                    verified_frame, verified_time = frame_index, now_ms
                elif (verified_frame is not None and frame_index-verified_frame <= self.gap_frames
                      and now_ms-verified_time <= self.gap_ms and motion < 2 and error <= 2):
                    score = old["score"]
            self.pairs[key] = {"pc": pc, "vc": vc, "time": now_ms, "frame": frame_index,
                               "verified": verified_frame is not None and frame_index-verified_frame <= self.gap_frames,
                               "verified_frame": verified_frame, "verified_time": verified_time,
                               "score": score, "vehicle": vehicle}
            if score is not None:
                associations[person["trackId"]] = {"vehicle": vehicle, "score": score}
        visible = {p["trackId"] for p in persons}
        uncertain = [{"trackId": p, "vehicleTrackId": v, "reason": "HUMAN_OCCLUDED"}
                     for (p, v), old in self.pairs.items() if old["verified"] and p not in visible]
        return associations, uncertain
