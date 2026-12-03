from copy import deepcopy
from types import SimpleNamespace
import logging

import numpy as np
import pytest

from mai_bench.production import ProductionAdapter,PacketSession,settings_for,modules
from mai_bench.provenance import repo_root

ROI=[[.25,.25],[.75,.25],[.75,.75],[.25,.75]]


def config(profile="CUSTOM",**options):
    return {"_base":str(repo_root()),"production":{"repo":str(repo_root()),"policy":{"sensitivityProfile":profile,**options},
            "settings":{"processing_fps":5,"person_conf":.35,"overlap_threshold":.15,"min_inside_frames":2,
                        "intrusion_dwell_ms":0,"event_cooldown_ms":0,"roi_exit_frames":2,"track_lost_frames":5}}}


def packet(t,tid=1,box=(200,200,300,300),cls=7,conf=.9,pose=True):
    d={"track_id":tid,"box":list(box),"class_id":cls,"confidence":conf}
    if pose:
        d["keypoints"]=[[0,0,0] for _ in range(17)]; d["keypoints"][15]=[250,250,.9]
    return {"fsm_observed_ms":t,"tracked":[d],"t":t/1000}


@pytest.mark.parametrize("profile",["LEGACY","NORMAL","CUSTOM","HIGH"])
def test_full_task_equivalence_profiles_and_variable_intervals(profile):
    cfg=config(profile)
    adapter=ProductionAdapter(cfg,ROI,640,480,{7:"person",12:"motorcycle",19:"bicycle"})
    _,Task=modules(cfg); session=PacketSession({7:"person",12:"motorcycle",19:"bicycle"})
    native=Task(SimpleNamespace(new_pose_session=lambda:session,new_detection_session=lambda:session,yolo_predict_kwargs=lambda:{}),
                settings_for(cfg),logging.getLogger("test"),SimpleNamespace(current=lambda:ROI))
    native.configure(cfg["production"]["policy"]);native.load()
    emitted=0
    for t,dx in [(0,0),(100,10),(300,30),(450,45),(1200,50),(1400,50)]:
        value=packet(t,box=(200+dx,200,300+dx,300)); session.set(value)
        a=adapter.process(value); b=native.process(np.zeros((480,640,3),np.uint8),{"observed_at_ms":t})
        assert a==b
        assert adapter.task.tracker.active_track_ids()==native.tracker.active_track_ids()
        emitted+=len(a["new_violations"])
    assert emitted==1


def test_legacy_requires_actual_visible_keypoints_and_boundary_inclusion():
    adapter=ProductionAdapter(config("LEGACY"),ROI,640,480,{7:"person"})
    for t in (0,200,400):
        assert not adapter.process(packet(t,pose=False))["violation"]
    p=packet(600);p["tracked"][0]["keypoints"][15]=[160,250,.9]
    assert not adapter.process(p)["violation"]
    p["fsm_observed_ms"]=800
    assert adapter.process(p)["violation"]


def test_fast_rider_hidden_legs_and_vehicle_only_negative():
    cfg=config("HIGH",riderAware=True,fastEntry=True)
    a=ProductionAdapter(cfg,[[.25,.5],[.75,.5],[.75,.75],[.25,.75]],640,480,{7:"person",12:"motorcycle"})
    emitted=[]
    for t,dx in [(0,0),(200,10),(400,20),(600,30)]:
        p=packet(t,box=(220+dx,100,260+dx,230),pose=False)
        p["tracked"]+=packet(t,tid=2,box=(190+dx,200,310+dx,320),cls=12,pose=False)["tracked"]
        emitted+=a.process(p)["new_violations"]
    assert len(emitted)==1 and emitted[0]["detectionSubtype"]=="MOTORCYCLE_RIDER"
    for t in (800,1000):
        p=packet(t,tid=2,box=(240,200,360,320),cls=12,pose=False)
        result=a.process(p)
        assert not result["violation"] and result["count"]==0


def test_occlusion_fragmentation_frame_drops_missing_tracks_multiple_cameras():
    cfg=config();a=ProductionAdapter(cfg,ROI,640,480,{7:"person"});b=ProductionAdapter(cfg,ROI,640,480,{7:"person"})
    assert not a.process(packet(0))["violation"]
    assert a.process(packet(200))["violation"]
    assert b.task.tracker.active_track_ids()==[]
    empty={"tracked":[],"fsm_observed_ms":300}
    assert not a.process(empty)["violation"]
    assert a.process({**packet(350),"stale":True}) is None
    assert not a.process(packet(400,tid=99))["violation"]
    assert a.task.tracker.active_track_ids()==[1]
    assert not b.process(packet(400,tid=99))["violation"]
    assert b.process(packet(600,tid=99))["violation"]
    for k in range(7):a.process({"tracked":[],"fsm_observed_ms":600+k*200})
    assert a.task.tracker.active_track_ids()==[]


def test_short_entries_intermittent_and_low_reliability_do_not_confirm():
    a=ProductionAdapter(config("HIGH",motionEntry=False,dwellMs=1000),ROI,640,480,{7:"person"})
    assert not a.process(packet(0,conf=.3))["violation"]
    assert not a.process(packet(200,conf=.3))["violation"]
    assert not a.process(packet(300,box=(0,0,20,20)))["violation"]
    assert not a.process(packet(500,conf=.3))["violation"]
    assert not a.process(packet(2000,conf=.3))["violation"]


def test_static_motion_gate_nonconvex_roi_and_no_person_checkpoint():
    poly=[[.2,.2],[.8,.2],[.8,.8],[.5,.5],[.2,.8]]
    a=ProductionAdapter(config("HIGH"),poly,640,480,{7:"person"})
    for t in range(0,1000,100):
        r=a.process(packet(t))
        assert not r["violation"]
        assert r["detections"][0]["confirmationReason"]=="INSUFFICIENT_ENTRY_MOTION"
    with pytest.raises(ValueError,match="person"):
        ProductionAdapter(config(),ROI,640,480,{12:"motorcycle"})


def test_timestamp_reversal_fails_and_single_class_falls_back():
    a=ProductionAdapter(config(riderAware=True),ROI,640,480,{7:"person"})
    a.process(packet(200));assert not a.task._vehicle_classes
    with pytest.raises(ValueError,match="Non-monotonic"):a.process(packet(100))
