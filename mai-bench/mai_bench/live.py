"""Read-only cohort collection. Telegram rates retain delivery denominators."""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from .common import labels,out_dir,p,read_jsonl_gz,videos
from .metrics import match


def _read_hook(root,since=None,until=None):
    frames=[]; events=[]; health=[]
    for file in sorted(root.glob("*.jsonl.gz")):
        for rec in read_jsonl_gz(file):
            rec['_log_session']=file.name
            if rec.get("type")=="logger_health":health.append(rec);continue
            if since is not None and rec.get("tw",0)<since or until is not None and rec.get("tw",0)>until:continue
            if rec["type"]=="frame":frames.append(rec)
            elif rec["type"]=="event":events.append(rec)
    return frames,events,health


def frame_timing(tw,f):
    values=np.asarray(tw,float)
    if len(values)<2:return {"frames":len(values),"measurement_status":"INSUFFICIENT_LOGS"}
    if not np.isfinite(values).all() or np.any(np.diff(values)<=0):raise ValueError("Duplicate/reversed frame timestamps")
    dt=np.diff(values); fps=(len(values)-1)/(values[-1]-values[0]); periods=np.maximum(1,np.round(dt*f))
    return {"frames":len(values),"duration_s":values[-1]-values[0],"f_eff":fps,"drop_rate":max(0,1-fps/f),
            "jitter_ms":np.std(dt-periods/f)/np.sqrt(2)*1000,"measurement_status":"MEASURED"}


def summarize_hook(cfg,since=None,until=None,tag=""):
    root=p(cfg,cfg["live"]["hook_log_dir"]);rows=[]
    for cam in sorted(root.iterdir() if root.exists() else []):
        if not cam.is_dir():continue
        frames,events,health=_read_hook(cam,since,until)
        if not frames:continue
        if any(r.get("schema_version")!=2 for r in frames) and cfg["project"].get("data_kind")!="SYNTHETIC":
            raise ValueError("Unversioned live logs cannot support scientific measurements")
        for session_id in sorted({r['_log_session'] for r in frames}):
            samples=[r for r in frames if r['_log_session']==session_id]
            closes=[r for r in health if r['_log_session']==session_id]
            fps=samples[0].get('target_fps',cfg['fsm']['f'])
            if any(r.get('target_fps',fps)!=fps for r in samples):raise ValueError('Split sessions when camera FPS changes')
            monotonic=all(r.get('processing_started_monotonic_s') is not None for r in samples)
            times=[r['processing_started_monotonic_s'] if monotonic else r.get('processing_started_epoch_s',r['tw']) for r in samples]
            ti=[r['ti'] for r in samples]
            rows.append({'camera_id':samples[0].get('camera_id',cam.name),'log_session':session_id,'tag':tag,**frame_timing(times,fps),
                         'clock_basis':'MONOTONIC' if monotonic else 'EPOCH_REQUIRES_STABILITY_CHECK',
                         'target_fps':fps,'t_inf_p50_ms':float(np.percentile(ti,50)),'t_inf_p95_ms':float(np.percentile(ti,95)),
                         'events_hook':sum(r['_log_session']==session_id for r in events),
                         'dropped_log_records':sum(r.get('dropped',0) for r in closes),
                         'log_health_status':'COMPLETE' if len(closes)==1 and not closes[0].get('write_errors') else 'INCOMPLETE',
                         'capture_skipped_frames':max(r.get('skipped_frames',0) for r in samples)-min(r.get('skipped_frames',0) for r in samples)})
    result=pd.DataFrame(rows)
    result.to_csv(out_dir(cfg,"live")/f"frames_summary{('_'+tag) if tag else ''}.csv",index=False)
    from .provenance import write_manifest
    write_manifest(cfg,"live",{"log_completeness":[r["log_health_status"] for r in rows]})
    return result


SQL_EVENTS="""SELECT e.id,e.camera_id,c.stream_name,e.event_type::text,e.confidence,e.image_url,e.timestamp,e.created_at
 FROM events e JOIN cameras c ON c.id=e.camera_id
 WHERE e.event_type::text='INTRUSION' AND e.timestamp BETWEEN %(since)s AND %(until)s
 AND e.camera_id=ANY(%(cameras)s) ORDER BY e.timestamp,e.id"""
SQL_DELIV="""SELECT id AS delivery_id,event_id,bot_id,recipient_id,status::text,media_outcome,sent_at,
 created_at AS queued_at,attempt_count,error_message FROM telegram_delivery_logs WHERE event_id=ANY(%(ids)s)"""
SQL_EVIDENCE="""SELECT id,event_id,type::text,url,object_key,captured_at,created_at FROM evidence WHERE event_id=ANY(%(ids)s)"""


def delivery_summary(deliveries):
    if deliveries.empty:return {"status":"NOT MEASURED","delivery_denominator":0}
    if deliveries.delivery_id.duplicated().any():raise ValueError("Duplicate delivery rows")
    media=deliveries.media_outcome.fillna("UNKNOWN")
    requested=media.isin(["PHOTO_SENT","PHOTO_FAILED","PHOTO_PENDING"])
    return {"status":"MEASURED","delivery_denominator":len(deliveries),"denominator_definition":"one stored (event,bot,recipient) delivery row",
            "photo_requested_denominator":int(requested.sum()),"photo_sent":int((media=="PHOTO_SENT").sum()),
            "photo_success_rate":float((media=="PHOTO_SENT").sum()/requested.sum()) if requested.any() else None,
            "text_only_sent":int((media=="TEXT_ONLY_SENT").sum()),"photo_failed":int((media=="PHOTO_FAILED").sum()),
            "text_fallback_sent":int(((media=='PHOTO_FAILED')&(deliveries.status=='SENT')).sum()),
            "photo_pending":int((media=="PHOTO_PENDING").sum()),"unknown_media":int((media=="UNKNOWN").sum()),
            "failed_deliveries":int((deliveries.status=="FAILED").sum()),"human_reading":"NOT MEASURED"}


def collect_db(cfg,since,until):
    try:
        import psycopg
        from psycopg.rows import dict_row
        connect=lambda dsn:psycopg.connect(dsn,connect_timeout=5,options="-c default_transaction_read_only=on",row_factory=dict_row)
    except ImportError:
        import psycopg2
        from psycopg2.extras import RealDictCursor
        connect=lambda dsn:psycopg2.connect(dsn,connect_timeout=5,options="-c default_transaction_read_only=on",cursor_factory=RealDictCursor)
    from contextlib import closing
    from .evidence import inspect_evidence
    from .provenance import write_manifest
    c=cfg["live"]; cams=list(c.get("camera_ids") or videos(cfg).camera_id.unique())
    if not cams or pd.Timestamp(until)<=pd.Timestamp(since):raise ValueError("Explicit camera cohort and bounded time interval required")
    dsn=os.environ[c["db_url_env"]] if c.get("db_url_env") else c["db_url"]
    with closing(connect(dsn)) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(SQL_EVENTS,{"since":since,"until":until,"cameras":cams}); event_rows=cur.fetchall()
            ids=[r["id"] for r in event_rows]
            cur.execute(SQL_DELIV,{"ids":ids}); delivery_rows=cur.fetchall()
            cur.execute(SQL_EVIDENCE,{"ids":ids}); evidence_rows=cur.fetchall()
    events=pd.DataFrame(event_rows,columns=["id","camera_id","stream_name","event_type","confidence","image_url","timestamp","created_at"])
    deliveries=pd.DataFrame(delivery_rows,columns=["delivery_id","event_id","bot_id","recipient_id","status","media_outcome","sent_at","queued_at","attempt_count","error_message"])
    evidence=pd.DataFrame(evidence_rows,columns=["id","event_id","type","url","object_key","captured_at","created_at"])
    if c.get("inspect_evidence",False):
        storage=dict(c.get("storage",{}))
        if storage.get("root"):storage["root"]=str(p(cfg,storage["root"]))
        checked=[]
        for record in evidence.to_dict("records"):
            owner=events[events.id==record["event_id"]].iloc[0]
            state=inspect_evidence(record["url"],storage,record["object_key"],owners=[str(owner.camera_id),str(owner.stream_name)]) if record["type"]=="IMAGE" else {"storage_status":"NOT MEASURED"}
            checked.append({**record,**state})
        evidence=pd.DataFrame(checked) if checked else evidence
    events["persisted"]=True
    events["evidence_metadata_count"]=events.id.map(evidence.groupby("event_id").size()).fillna(0).astype(int)
    directory=out_dir(cfg,"live")
    events.to_csv(directory/"events_db.csv",index=False)
    deliveries.to_csv(directory/"deliveries_db.csv",index=False)
    evidence.to_csv(directory/"evidence_db.csv",index=False)
    summary=delivery_summary(deliveries)
    (directory/"delivery_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    write_manifest(cfg,"collect",{"cohort":{"since":since,"until":until,"camera_ids":cams},"delivery_metrics":summary})
    return load_events_csv(str(directory/"events_db.csv"))


def load_events_csv(path):
    df=pd.read_csv(path)
    for col in ("timestamp","created_at","sent_at"):
        if col in df:df[col]=pd.to_datetime(df[col],utc=True,errors="raise")
    return df


def live_latency(cfg,events):
    directory=out_dir(cfg,"live"); rows=[]
    offsets=cfg.get("live",{}).get("clock_offsets",{})
    needed={"recorder_s","aicam_s","backend_s","measured_at","uncertainty_ms"}
    if not needed<=set(offsets):
        (directory/"latency_status.json").write_text(json.dumps({"status":"NOT MEASURED","reason":"Measured clock offsets required"}))
        (directory/'latency.csv').write_text('video,kind,L_core_s,L_telegram_s,L_e2e_s,rule_confirmation_latency_s\n')
        return pd.DataFrame()
    if not all(np.isfinite(float(offsets[k])) for k in ('recorder_s','aicam_s','backend_s','uncertainty_ms')) or float(offsets['uncertainty_ms'])<0:
        raise ValueError('Clock offsets must be finite with nonnegative uncertainty')
    vids=videos(cfg); lab=labels(cfg)
    delivery_path=directory/"deliveries_db.csv"
    deliveries=pd.read_csv(delivery_path) if delivery_path.exists() else pd.DataFrame()
    used_event_ids=set()
    hook_events={}
    hook_root=p(cfg,cfg.get('live',{}).get('hook_log_dir','data/hook_logs'))
    for camera in hook_root.iterdir() if hook_root.exists() else []:
        if camera.is_dir():
            for event in _read_hook(camera)[1]:
                if event.get('backend_event_id'):hook_events[event['backend_event_id']]=event
    for v in vids.to_dict("records"):
        if not v.get("frames_csv") or pd.isna(v["frames_csv"]):continue
        frames=pd.read_csv(p(cfg,v["frames_csv"]))
        if frames.t_video_s.duplicated().any() or not frames.t_video_s.is_monotonic_increasing:raise ValueError("Invalid recorder mapping")
        L=lab[lab.video==v["video"]].copy()
        if L.empty:continue
        if L.t_start_s.min()<frames.t_video_s.min() or L.t_end_s.max()>frames.t_video_s.max():raise ValueError("Labels outside recorder clock mapping")
        for col in ("t_start_s","t_end_s"):
            L[col]=np.interp(L[col],frames.t_video_s,frames.t_wall_epoch)-float(offsets["recorder_s"])
        E=events[events.camera_id==v["camera_id"]].copy()
        E=E[~E.id.isin(used_event_ids)]
        E["t_alert_s"]=E.timestamp.map(lambda t:t.timestamp())-float(offsets["aicam_s"])
        E["video"]=v["video"];E["alert_id"]=E.id
        # Event timestamp is AI-Cam event construction, not task confirmation.
        for paired in match(L,E,float(cfg["eval"]["delta_s"]))["matches"]:
            event=E[E.id==paired["alert_id"]].iloc[0]; entry=paired["t_enter_s"]
            used_event_ids.add(event.id)
            persisted=event.created_at.timestamp()-float(offsets["backend_s"])
            hook=hook_events.get(event.id,{})
            confirmation=(float(hook['confirmed_epoch_s'])-float(offsets['aicam_s'])) if hook.get('confirmed_epoch_s') is not None else None
            rows.append({"video":v["video"],"kind":"TP","event_id_db":event.id,"gt_event_id":paired["event_id"],
                         "L_core_s":persisted-entry,"rule_confirmation_latency_s":confirmation-entry if confirmation is not None else None,
                         "event_construction_latency_s":paired["t_alert_s"]-entry})
            if not deliveries.empty:
                for d in deliveries[(deliveries.event_id==event.id)&(deliveries.status=="SENT")].to_dict("records"):
                    sent=pd.Timestamp(d["sent_at"]).timestamp()-float(offsets["backend_s"])
                    rows.append({"video":v["video"],"kind":"DELIVERY","event_id_db":event.id,"delivery_id":d["delivery_id"],
                                 "L_telegram_s":sent-persisted,
                                 "L_e2e_s":sent-entry if cfg['live'].get('gt_time_reference')=='synchronized_external_ground_truth' else None,
                                 "media_outcome":d["media_outcome"]})
    result=pd.DataFrame(rows,columns=['video','kind','event_id_db','gt_event_id','delivery_id','L_core_s',
                                     'rule_confirmation_latency_s','event_construction_latency_s','L_telegram_s','L_e2e_s','media_outcome'])
    result.to_csv(directory/"latency.csv",index=False)
    from .provenance import write_manifest
    write_manifest(cfg,'latency',{'latency_rows':len(result),'gt_time_reference':cfg['live'].get('gt_time_reference','decoded_frame_arrival'),
                                'end_to_end_status':'MEASURED' if cfg['live'].get('gt_time_reference')=='synchronized_external_ground_truth' and result.L_e2e_s.notna().any() else 'NOT MEASURED'})
    return result
