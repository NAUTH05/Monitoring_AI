"""Manuscript 4a evidence exports; missing measurements remain explicit."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import metrics as M
from .check import validate
from .common import CONFIGS,det_path,labels,negatives,out_dir,read_jsonl_gz,videos
from .rules import alerts_for_video,production_alerts
from .provenance import write_manifest,sha256,verify_cache


def _clean(value):
    if isinstance(value,dict):return {str(k):_clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [_clean(v) for v in value]
    if isinstance(value,(float,np.floating)) and not math.isfinite(value):return None
    if isinstance(value,np.generic):return value.item()
    return value


def _alerts(cfg,rows,variant,**override):
    values=[]
    for row in rows.to_dict("records"):
        if variant=="DEV_DECLARED":values+=production_alerts(cfg,row["video"],row)
        else:values+=alerts_for_video(cfg,row["video"],row["roi_file"],variant,**override)
    return pd.DataFrame(values,columns=["video","config","t_alert_s","track_id"])


def duration(cfg,rows):
    seconds=0
    for video in rows.video:
        it=read_jsonl_gz(det_path(cfg,video));meta=next(it)["meta"]
        frames=list(it)
        if not frames:raise ValueError("Empty replay cache cannot define evaluation exposure")
        seconds+=float(meta.get("duration_s",frames[-1]["t"]+1/meta["f"]))
    return seconds/3600


def tune(cfg):
    validate(cfg)
    table=videos(cfg); validation=table[table.split=="val"]
    for row in validation.to_dict('records'):verify_cache(cfg,row)
    lab=labels(cfg); lab=lab[lab.split=="val"]
    if validation.empty or lab.empty:raise ValueError("Tuning requires a labeled validation split; never substitute test")
    hours=duration(cfg,validation); sweep=[]; selected={}
    for variant in ("C2","C3","C4","C5"):
        for tau in (cfg["eval"]["tau_grid"] if variant!="C4" else [cfg["fsm"]["tau"]]):
            for td in cfg["eval"]["td_grid_ms"]:
                al=_alerts(cfg,validation,variant,overlap_threshold=float(tau),intrusion_dwell_ms=int(td))
                score=M.scores(M.match(lab,al,float(cfg["eval"]["delta_s"])),hours)
                sweep.append({"config":variant,"tau":float(tau),"Td_ms":int(td),**{k:score[k] for k in ("precision","recall","f1","fa_per_h")}})
        candidates=[s for s in sweep if s["config"]==variant]
        if cfg["eval"].get("select")=="recall_at_fa":
            candidates=[s for s in candidates if s["fa_per_h"]<=cfg["eval"]["max_fa_per_h"]]
            if not candidates:raise ValueError("No validation candidate satisfies false-alert ceiling")
        primary='recall' if cfg['eval'].get('select')=='recall_at_fa' else 'f1'
        best=max(candidates,key=lambda s:(s[primary] if math.isfinite(s[primary]) else -1,s['precision'] if math.isfinite(s['precision']) else -1))
        selected[variant]={"overlap_threshold":best["tau"],"intrusion_dwell_ms":best["Td_ms"]}
    out=out_dir(cfg,"report")
    pd.DataFrame(sweep).to_csv(out/"validation_sweep.csv",index=False)
    freeze={"selected":selected,"validation_cache_hashes":{v:sha256(det_path(cfg,v)) for v in validation.video},
            "validation_labels":lab.to_dict("records"),"grid":{"tau":cfg["eval"]["tau_grid"],"dwell":cfg["eval"]["td_grid_ms"]},
            "selection_contract":{'eval':cfg['eval'],'fsm':cfg['fsm']},
            "manifest_id":write_manifest(cfg,"tune")["manifest_id"]}
    (out/"selection.json").write_text(json.dumps(_clean(freeze),indent=2),encoding="utf-8")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(7,4))
    data=pd.DataFrame(sweep)
    for variant,g in data.groupby("config"):
        td=selected[variant]["intrusion_dwell_ms"];g=g[g.Td_ms==td].sort_values("tau")
        ax.plot(g.recall,g.precision,marker="o",label=variant)
    ax.set(xlabel="Recall (validation only)",ylabel="Precision excluding DUP",title="SYNTHETIC / NOT FOR PUBLICATION" if cfg["project"]["data_kind"]=="SYNTHETIC" else "Validation research-rule sweep")
    ax.legend();fig.tight_layout();fig.savefig(out/"fig2_validation_pr.png",dpi=180);plt.close(fig)
    return freeze


def hypotheses(policy):
    high=policy.get("fastEntry",False) or policy.get("sensitivityProfile")=="HIGH"
    return [
        {"hypothesis":"H1","scope":"4b fixed-cadence uninterrupted identity, no fast-entry or motion gate","deployed_applicability":"NOT APPLICABLE" if high else "CONDITIONAL: verify assumptions","status":"NOT MEASURED"},
        {"hypothesis":"H2","scope":"Historical C2 vs C3; complete negative flags and independently estimated two-state Markov noise","deployed_applicability":"NOT APPLICABLE: dev already resets entering dwell","status":"NOT MEASURED"},
        {"hypothesis":"H3","scope":"Independent identity fragmentation without short-gap recovery; identity ground truth required","deployed_applicability":"NOT APPLICABLE: dev performs continuity recovery","status":"NOT MEASURED"},
        {"hypothesis":"H4","scope":"Common detector/physical ROI ground truth; historical bbox/foot/hybrid C2/C4/C5","deployed_applicability":"HISTORICAL COMPARISON ONLY; pose/rider footprints differ","status":"NOT MEASURED"},
        {"hypothesis":"H5","scope":"Measured acquisition cadence, independent missing-frame assumptions checked against burst logs","deployed_applicability":"CONDITIONAL; replay real cadence, do not assume IID drops","status":"NOT MEASURED"}]


def run(cfg,repo=None):
    validation=validate(cfg)
    out=out_dir(cfg,"report"); table=videos(cfg); lab=labels(cfg)
    for row in table.to_dict('records'):verify_cache(cfg,row)
    provenance=write_manifest(cfg,"report")
    from .production import baseline_label
    deployed_name=baseline_label(cfg,table.to_dict('records'))
    kind=cfg["project"]["data_kind"]
    scientific=kind in {"SYNTHETIC","EMPIRICAL"} and not table.empty
    dataset=table.groupby("split").agg(videos=("video","count"),sessions=("phien","nunique"),cameras=("camera_id","nunique")).reset_index()
    dataset["ground_truth_status"]="NOT ANNOTATED" if kind=="UNLABELLED" else "SYNTHETIC" if kind=="SYNTHETIC" else "ADJUDICATED"
    details=[]
    for row in table.to_dict('records'):
        cache=det_path(cfg,row['video'])
        meta=next(read_jsonl_gz(cache))['meta'] if cache.is_file() else {}
        details.append({'video':row['video'],'session':row['phien'],'split':row['split'],'camera_id':row['camera_id'],
                        'source_fps':meta.get('fps_src'),'target_processing_fps':meta.get('f'),
                        'width':meta.get('w'),'height':meta.get('h'),'evaluated_seconds':meta.get('duration_s'),
                        'policy':meta.get('effective_config',{}).get('profile'),
                        'cadence_mode':meta.get('mode'),'annotations':kind,
                        'gt_events':int((lab.video==row['video']).sum()) if kind!='UNLABELLED' else None})
    pd.DataFrame(details).to_csv(out/"table3_dataset.csv",index=False)
    event_rows=[]; strata=[]; stats=[]; missing=[]
    if scientific:
        test=table[table.split=="test"]; target=lab[lab.split=="test"]
        if test.empty:raise ValueError("No held-out test split")
        selection={}
        if cfg["eval"].get("tune",False):
            frozen=json.loads((out/"selection.json").read_text())
            if frozen.get('selection_contract')!={'eval':cfg['eval'],'fsm':cfg['fsm']}:
                raise ValueError('Tuning parameters changed after freeze; retune explicitly')
            val=table[table.split=="val"]
            if frozen["validation_cache_hashes"]!={v:sha256(det_path(cfg,v)) for v in val.video} or frozen["validation_labels"]!=_clean(lab[lab.split=="val"].to_dict("records")):
                raise ValueError("Validation data changed after freeze; retune explicitly")
            selection=frozen["selected"]
        hours=duration(cfg,test); hits={}; all_ids=set(zip(target.video,target.event_id))
        for row in test.to_dict('records'):
            meta=next(read_jsonl_gz(det_path(cfg,row['video'])))['meta']
            if (target[target.video==row['video']].t_end_s>meta['duration_s']).any():
                raise ValueError('Ground truth exceeds evaluated replay exposure')
        for variant in ["DEV_DECLARED",*CONFIGS]:
            alerts=_alerts(cfg,test,variant,**selection.get(variant,{}))
            matched=M.match(target,alerts,float(cfg["eval"]["delta_s"]))
            hits[variant]=matched["hit"]
            score=M.scores(matched,hours)
            score["f1_ci"]=M.bootstrap_f1(target,alerts,float(cfg["eval"]["delta_s"]),cfg["eval"]["bootstrap"],cfg["eval"]["seed"],test[["video","phien"]])
            event_rows.append({"policy":deployed_name if variant=="DEV_DECLARED" else variant,"category":"DEPLOYED_DECLARED" if variant=="DEV_DECLARED" else "HISTORICAL_4B",**score,"status":"MEASURED"})
            event_rows[-1].pop("hit",None)
            alerts.to_csv(out_dir(cfg,"alerts")/f"test_{variant}.csv",index=False)
            for name,group in target.groupby("tang"):
                count=sum((v,e) in matched["hit"] for v,e in zip(group.video,group.event_id))
                strata.append({"policy":variant,"stratum":name,"n":len(group),"recall":count/len(group),"recall_ci":M.wilson(count,len(group))})
            negative=negatives(cfg)
            negative=negative[negative.video.isin(test.video)]
            for name,group in negative.groupby('tang'):
                counts=[int(((alerts.video==r.video)&(alerts.t_alert_s>=r.t_start_s)&(alerts.t_alert_s<=r.t_end_s)).sum()) for r in group.itertuples()]
                exposure=float((group.t_end_s-group.t_start_s).sum())/3600
                strata.append({'policy':variant,'stratum':name+' (negative)','n':len(group),
                               'trigger_rate':sum(n>0 for n in counts)/len(group),'alerts_per_hour':sum(counts)/exposure if exposure else None})
        for a,b in [("C2","C3"),("C2","C4"),("C2","C5"),("C1","C2")]:
            n01,n10,stat,pval=M.mcnemar(hits[a],hits[b],all_ids)
            stats.append({"pair":f"{a}:{b}","n01":n01,"n10":n10,"statistic":stat,"p":pval})
        adjusted=M.holm({r["pair"]:r["p"] for r in stats})
        for r in stats:r["p_holm"]=adjusted[r["pair"]]
    else:
        missing.append("Adjudicated complete ground-truth labels and held-out test sessions")
        event_rows=[{"status":"NOT MEASURED","reason":missing[-1]}]
        strata=[{"status":"NOT MEASURED","reason":"No verified stratified annotations"}]
    pd.DataFrame(event_rows).to_csv(out/"table4_event_results.csv",index=False)
    pd.DataFrame(strata).to_csv(out/"table5_stratified.csv",index=False)
    pd.DataFrame(stats).to_csv(out/"mcnemar_holm.csv",index=False)
    hypothesis=hypotheses(cfg["production"]["policy"])
    pd.DataFrame(hypothesis).to_csv(out/"table6_hypotheses.csv",index=False)
    live=out_dir(cfg,"live")
    operational=[]
    if (live/"delivery_summary.json").exists():
        d=json.loads((live/"delivery_summary.json").read_text())
        operational=[{"metric":k,"value":v,"status":d["status"]} for k,v in d.items() if isinstance(v,(int,float)) or v is None]
    if not operational:operational=[{"metric":"Telegram/evidence/live latency","value":None,"status":"NOT MEASURED"}]
    if (live/'latency.csv').is_file() and (live/'latency.csv').stat().st_size>1:
        lat=pd.read_csv(live/'latency.csv')
        for metric in ('rule_confirmation_latency_s','L_core_s','L_telegram_s','L_e2e_s'):
            values=lat[metric].dropna() if metric in lat else pd.Series(dtype=float)
            operational.append({'metric':metric,'p50':float(values.quantile(.5)) if len(values) else None,
                                'p95':float(values.quantile(.95)) if len(values) else None,
                                'denominator':len(values),'gt_time_reference':cfg.get('live',{}).get('gt_time_reference','decoded_frame_arrival'),
                                'status':'MEASURED' if len(values) else 'NOT MEASURED'})
    if (live/'evidence_db.csv').is_file():
        evidence_rows=pd.read_csv(live/'evidence_db.csv')
        for metric in ('file_exists','readable','image_decodable'):
            values=evidence_rows[metric].dropna() if metric in evidence_rows else pd.Series(dtype=float)
            operational.append({'metric':metric,'value':float(values.astype(bool).mean()) if len(values) else None,
                                'denominator':len(values),'status':'MEASURED' if len(values) else 'NOT MEASURED'})
    pd.DataFrame(operational).to_csv(out/"table7_operational.csv",index=False)
    scale=_scalability(cfg)
    pd.DataFrame(scale).to_csv(out/"table8_scalability.csv",index=False)
    missing+=['Independent field evidence for H1-H5','Synchronized live GT and clock offset measurements','Required replicated camera scalability trials','Human privacy review of Figure 3']
    (out/"missing-evidence.md").write_text("# Missing evidence\n\n"+'\n'.join('- '+m for m in missing)+'\n',encoding="utf-8")
    evidence=[]
    for number,file in [(3,"table3_dataset.csv"),(4,"table4_event_results.csv"),(5,"table5_stratified.csv"),(6,"table6_hypotheses.csv"),(7,"table7_operational.csv"),(8,"table8_scalability.csv")]:
        for record in pd.read_csv(out/file).to_dict("records"):
            for metric,value in record.items():
                evidence.append({"manuscript_location":f"4a Table {number}","metric_name":metric,"value":_clean(value),"result_file":file,
                    "result_sha256":sha256(out/file),"source_dataset":[d["sha256"] for d in provenance["datasets"]],
                    "run_id":provenance["run_id"],"code_commit":provenance["repo_sha"],"manifest_id":provenance["manifest_id"],
                    "calculation_method":"mai_bench.report 0.2.0; Wilson / cluster bootstrap / Hungarian matching as applicable"})
    for number,file,status in [(2,'fig2_validation_pr.png','VALIDATION ONLY'),(3,None,'NOT MEASURED: manual privacy review required')]:
        evidence.append({'manuscript_location':f'4a Figure {number}','metric_name':'validation precision-recall' if number==2 else 'privacy-reviewed field example',
                         'result_file':file if file and (out/file).is_file() else None,
                         'result_sha256':sha256(out/file) if file and (out/file).is_file() else None,
                         'source_dataset':[d['sha256'] for d in provenance['datasets']],
                         'run_id':provenance['run_id'],'code_commit':provenance['repo_sha'],'manifest_id':provenance['manifest_id'],
                         'calculation_method':'validation-only frozen grid' if number==2 else 'human privacy review required','status':status})
    (out/"evidence-map.json").write_text(json.dumps(_clean(evidence),indent=2),encoding="utf-8")
    result={"provenance":provenance,"validation":validation,"event_results":event_rows,"hypotheses":hypothesis,"missing_evidence":missing,
            "publication_status":"SYNTHETIC / NOT FOR PUBLICATION" if kind=="SYNTHETIC" else "INCOMPLETE / NOT SUBMISSION READY"}
    (out/"results.json").write_text(json.dumps(_clean(result),indent=2,allow_nan=False),encoding="utf-8")
    (out/"results.md").write_text(f"# Manuscript 4a evidence\n\n**{result['publication_status']}**\n\nRepository: {provenance['repo_sha']}\n\nTables 3–8 and Figures 2–3 are mapped in evidence-map.json. Missing evidence is listed in missing-evidence.md. DEV_DECLARED is a recorded experimental dev policy; it is not an observed live deployment. Historical C0–C5 describe manuscript 4b only. No values have been inserted into either original manuscript.\n",encoding="utf-8")
    print(f"[report] {out}; {result['publication_status']}")
    return result


def _scalability(cfg):
    from .common import p
    from .live import summarize_hook
    file=cfg.get('live',{}).get('scale_csv')
    if not file or not p(cfg,file).is_file():
        return [{'status':'NOT MEASURED','reason':'Five ten-minute trials per camera count required'}]
    trials=[]
    for row in pd.read_csv(p(cfg,file)).to_dict('records'):
        logs=summarize_hook(cfg,row['start_epoch'],row['end_epoch'],str(row['tag']))
        monitor=out_dir(cfg,'monitor')/(str(row['tag'])+'.csv')
        resource=pd.read_csv(monitor) if monitor.is_file() else pd.DataFrame()
        if not resource.empty:
            resource=resource[(resource.t_epoch>=row['start_epoch'])&(resource.t_epoch<=row['end_epoch'])]
        valid=(row['end_epoch']-row['start_epoch']>=600 and len(logs)==int(row['cameras'])
               and (logs.get('dropped_log_records',pd.Series([1]))==0).all()
               and (logs.get('log_health_status',pd.Series(['MISSING']))=='COMPLETE').all()
               and (logs.get('duration_s',pd.Series([0]))>=599).all()
               and (logs.get('clock_basis',pd.Series(['MISSING']))=='MONOTONIC').all())
        trials.append({'tag':row['tag'],'cameras':int(row['cameras']),'valid':bool(valid),
                       'fps':float(logs.f_eff.mean()) if not logs.empty else None,
                       'task_p95_ms':float(logs.t_inf_p95_ms.max()) if not logs.empty else None,
                       'cpu_pct':float(resource.cpu_pct.mean()) if 'cpu_pct' in resource else None,
                       'gpu_pct':float(resource.gpu_util_pct.mean()) if 'gpu_util_pct' in resource else None})
    output=[]
    for n,g in pd.DataFrame(trials).groupby('cameras'):
        good=g[g.valid]
        output.append({'cameras':int(n),'valid_trials':len(good),'status':'MEASURED' if len(good)>=5 else 'INSUFFICIENT_REPLICATION',
                       'fps_mean':float(good.fps.mean()) if len(good)>=5 else None,
                       'fps_std':float(good.fps.std()) if len(good)>=5 else None,
                       'task_p95_mean_ms':float(good.task_p95_ms.mean()) if len(good)>=5 else None})
        for metric in ('task_p95_ms','cpu_pct','gpu_pct'):
            measured=good[metric].dropna()
            output[-1][metric+'_mean']=float(measured.mean()) if len(measured)>=5 else None
            output[-1][metric+'_std']=float(measured.std()) if len(measured)>=5 else None
            output[-1][metric+'_trials']=len(measured)
    return output
