"""Opt-in bounded telemetry. No image data, API calls or decision mutation."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import queue
import re
import threading
import time
import uuid
from pathlib import Path


class FrameLogger:
    def __init__(self, root, camera_id, provenance=None, capacity=512):
        self.camera_id=str(camera_id)
        safe=self.camera_id if re.fullmatch(r"[A-Za-z0-9_-]{1,128}",self.camera_id) else hashlib.sha256(self.camera_id.encode()).hexdigest()
        self.dir=Path(root)/safe
        self.dir.mkdir(parents=True,exist_ok=True)
        self.q=queue.Queue(maxsize=capacity)
        self.dropped=self.written=self.errors=0
        self._closed=False
        self._stop=threading.Event()
        self._file_id=uuid.uuid4().hex
        self._th=threading.Thread(target=self._run,daemon=True,name=f"mai-bench-{safe}")
        self.put({"type":"run_header","tw":time.time(),"camera_id":self.camera_id,"provenance":provenance})
        self._th.start()

    @classmethod
    def from_env(cls,camera_id):
        if os.getenv("MAI_BENCH_ENABLED","").lower() != "true": return None
        root, manifest=os.getenv("MAI_BENCH_LOG_DIR"),os.getenv("MAI_BENCH_MANIFEST")
        if not root or not manifest: raise ValueError("Enabled hook needs MAI_BENCH_LOG_DIR and MAI_BENCH_MANIFEST")
        provenance=json.loads(Path(manifest).read_text(encoding="utf-8"))
        if not provenance.get("manifest_id"): raise ValueError("Missing provenance manifest_id")
        from .provenance import source_hashes,repo_root,git
        runtime_repo=repo_root()
        if provenance.get('source_hashes')!=source_hashes(runtime_repo) or provenance.get('repo_sha')!=git(runtime_repo,'rev-parse','HEAD'):
            raise ValueError('Hook manifest differs from the active runtime source')
        return cls(root,camera_id,provenance)

    def put(self,record):
        if self._closed:
            self.dropped+=1; return
        try: self.q.put_nowait({"schema_version":2,"camera_id":self.camera_id,**record})
        except queue.Full: self.dropped+=1

    def frame(self,record):
        self.put({"type":"frame",**record})

    def event(self,ai_event_id,backend_event_id,event_time,**timestamps):
        self.put({"type":"event","tw":time.time(),"ai_event_id":ai_event_id,"backend_event_id":backend_event_id,
                  "event_time":event_time.isoformat(),**timestamps})

    def describe(self):
        return {"queued":self.q.qsize(),"capacity":self.q.maxsize,"dropped":self.dropped,"written":self.written,
                "write_errors":self.errors,"closed":self._closed,"writer_alive":self._th.is_alive()}

    def _run(self):
        handle=None
        try:
            handle=gzip.open(self.dir/f"{time.strftime('%Y%m%d_%H',time.gmtime())}_{self._file_id}.jsonl.gz","wt",encoding="utf-8")
            while not self._stop.is_set() or not self.q.empty():
                try: rec=self.q.get(timeout=.1)
                except queue.Empty: continue
                try:
                    handle.write(json.dumps(rec,separators=(",",":"),allow_nan=False)+"\n")
                    self.written+=1
                except Exception:
                    self.errors+=1; self.dropped+=1
                finally: self.q.task_done()
            handle.write(json.dumps({"type":"logger_health","tw":time.time(),"camera_id":self.camera_id,
                                      "dropped":self.dropped,"written":self.written,"write_errors":self.errors})+"\n")
        except Exception:
            self.errors+=1
            while True:
                try:self.q.get_nowait();self.dropped+=1;self.q.task_done()
                except queue.Empty:break
        finally:
            if handle: handle.close()

    def close(self):
        self._closed=True
        self._stop.set()
        self._th.join(timeout=5)
        return not self._th.is_alive()


def task_input(task):
    session=getattr(task,"_pose_session",None)
    result=getattr(session,"benchmark_result",None)
    if result is None:return {}
    rows=[]
    if result.boxes is not None and result.boxes.id is not None:
        poses=result.keypoints.data.tolist() if getattr(result,"keypoints",None) is not None else None
        for i,(b,tid,c,cls) in enumerate(zip(result.boxes.xyxy.tolist(),result.boxes.id.tolist(),result.boxes.conf.tolist(),result.boxes.cls.tolist())):
            row={"track_id":int(tid),"box":b,"confidence":float(c),"class_id":int(cls)}
            if poses is not None:row["keypoints"]=poses[i]
            rows.append(row)
    return {"tracked":rows,"class_names":session.model.names,
            "effective_config":vars(task.config).copy()}
