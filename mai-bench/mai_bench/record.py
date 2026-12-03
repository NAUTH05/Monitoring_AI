"""Record decoded-frame arrival clocks without exposing the source credentials.

Encoded-video time is k / writer FPS. Arrival time is not the camera sensor's
exposure time; true end-to-end latency needs an independently calibrated GT clock.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import time
from pathlib import Path

import cv2


def run(src: str, out: str, minutes: float, fps: float | None = None) -> None:
    if not math.isfinite(minutes) or minutes<=0:raise ValueError('Positive recording duration required')
    outp=Path(out).resolve();fcsv=outp.with_suffix('.frames.csv');sidecar=outp.with_suffix('.provenance.json')
    if any(f.exists() for f in (outp,fcsv,sidecar)):raise FileExistsError('Choose a new recording basename')
    cap=cv2.VideoCapture(int(src) if src.isdigit() else src)
    if not cap.isOpened():raise ValueError('Cannot open recording source')
    source_fps=cap.get(cv2.CAP_PROP_FPS)
    writer_fps=float(fps or source_fps or 25.)
    if not math.isfinite(writer_fps) or writer_fps<=0:raise ValueError('Invalid writer FPS')
    ok,frame=cap.read();arrival_wall=time.time();arrival_mono=time.monotonic()
    if not ok:cap.release();raise ValueError('No decoded frame from recording source')
    h,w=frame.shape[:2];outp.parent.mkdir(parents=True,exist_ok=True)
    writer=cv2.VideoWriter(str(outp),cv2.VideoWriter_fourcc(*'mp4v'),writer_fps,(w,h))
    if not writer.isOpened():cap.release();raise ValueError('Video writer could not open')
    end=time.monotonic()+minutes*60;k=0
    try:
        with open(fcsv,'x',newline='',encoding='utf-8') as fh:
            log=csv.writer(fh);log.writerow(['k','t_video_s','t_wall_epoch','capture_monotonic_s','time_reference'])
            while ok and time.monotonic()<end:
                writer.write(frame)
                log.writerow([k,k/writer_fps,arrival_wall,arrival_mono,'decoded_frame_arrival'])
                k+=1
                ok,frame=cap.read();arrival_wall=time.time();arrival_mono=time.monotonic()
    finally:writer.release();cap.release()
    from .provenance import manifest,sha256,repo_root
    root=repo_root()
    cfg={'_base':str(outp.parent),'project':{'run_id':outp.stem,'data_kind':'UNLABELLED','out_dir':'.'},
         'production':{'repo':str(root)},'data':{'videos_csv':'__capture_only_no_dataset__.csv'}}
    result=manifest(cfg,'record',{'source_identifier_sha256':hashlib.sha256(src.encode()).hexdigest(),
                                'model_scope':'NOT USED: capture only','camera_settings':'NOT MEASURED',
                                'capture':{'frames':k,'source_fps_metadata':source_fps,'writer_fps':writer_fps,
                                           'resolution':[w,h],'time_reference':'decoded_frame_arrival'},
                                'artifacts':{outp.name:sha256(outp),fcsv.name:sha256(fcsv)}})
    sidecar.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(f'[record] {k} decoded frames; source credentials omitted; {outp}')
