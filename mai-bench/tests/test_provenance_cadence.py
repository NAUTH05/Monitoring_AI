import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pandas as pd
import pytest

from mai_bench.common import det_path,read_jsonl_gz
from mai_bench.provenance import verify_cache
from test_pipeline import make


def test_manifest_redacts_credentials_and_serializes_windows_paths():
    from mai_bench.provenance import clean
    value=clean({'minio_access_key':'private-value','db_dsn':'private-value',
                 'checkpoint':Path('model.pt'),'nested':{'api_key':'private-value','source':'rtsp://private-value'}})
    serialized=json.dumps(value)
    assert 'private-value' not in serialized and value['checkpoint']=='model.pt'


def test_cache_drift_is_rejected(tmp_path):
    cfg=make(tmp_path);row=pd.read_csv(Path(cfg['_base'])/'data/videos.csv').iloc[0].to_dict()
    verify_cache(cfg,row)
    roi=Path(cfg['_base'])/row['roi_file']
    roi.write_text('[[0,0],[1,0],[1,1]]')
    with pytest.raises(ValueError,match='provenance changed'):verify_cache(cfg,row)


def test_kappa_includes_jointly_reviewed_negative_only_videos(tmp_path):
    from mai_bench.label import kappa
    cfg=make(tmp_path);root=Path(cfg['_base'])
    A=pd.DataFrame([['demo_0.mp4',1,2.,6.]],columns=['video','event_id','t_start_s','t_end_s'])
    for name in ('A','B'):A.to_csv(root/f'data/labels_{name}.csv',index=False)
    coverage=pd.DataFrame([[f'demo_{v}.mp4',name,0.,10.] for v in range(4) for name in ('A','B')],
                          columns=['video','annotator','t_start_s','t_end_s'])
    coverage.to_csv(root/'data/coverage.csv',index=False);cfg['data']['review_coverage_csv']='data/coverage.csv'
    result=kappa(cfg,'A','B')
    assert result['windows']==40 and result['kappa']==1
    assert result['positive_prevalence']==[.1,.1]
    cfg['data'].pop('review_coverage_csv')
    with pytest.raises(ValueError,match='review_coverage'):kappa(cfg,'A','B')


def test_readonly_collector_empty_cohort_preserves_evidence_schema(tmp_path,monkeypatch):
    from mai_bench.live import collect_db
    cfg=make(tmp_path);cfg['live']['inspect_evidence']=True
    statements=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params=None):statements.append(sql)
        def fetchall(self):return []
    class Connection:
        def cursor(self):return Cursor()
        def close(self):pass
    def connect(dsn,**options):
        assert 'default_transaction_read_only=on' in options['options']
        return Connection()
    monkeypatch.setitem(sys.modules,'psycopg',SimpleNamespace(connect=connect))
    monkeypatch.setitem(sys.modules,'psycopg.rows',SimpleNamespace(dict_row=object()))
    monkeypatch.setenv('MAI_BENCH_READONLY_DSN','not-a-real-connection')
    events=collect_db(cfg,'2026-12-03T00:00:00Z','2026-12-03T00:01:00Z')
    assert events.empty and statements[0]=='SET TRANSACTION READ ONLY'
    assert all(sql.startswith(('SET TRANSACTION READ ONLY','SELECT')) for sql in statements)
    evidence=pd.read_csv(Path(cfg['_base'])/'runs/demo/live/evidence_db.csv')
    assert 'event_id' in evidence and evidence.empty


def test_observed_cadence_records_stale_drop_and_capture_clock(tmp_path,monkeypatch):
    import numpy as np
    import mai_bench.check as check
    import mai_bench.replay as replay
    from mai_bench.production import modules
    cfg=make(tmp_path);root=Path(cfg['_base'])
    cfg['project']['out_dir']='runs/observed';cfg['replay']['mode']='observed_cadence'
    table=pd.read_csv(root/'data/videos.csv').iloc[:1].copy();table['cadence_csv']='data/cadence.csv'
    table.to_csv(root/'data/videos.csv',index=False)
    pd.DataFrame([[0,0.,100.,1000.,1,False],[2,.4,100.4,1000.4,3,True],[5,1.,101.,1001.,6,False]],
                 columns=['source_frame_index','t_video_s','capture_monotonic_s','processing_started_epoch_s','source_sequence','stale']).to_csv(root/'data/cadence.csv',index=False)
    monkeypatch.setattr(check,'validate',lambda *a,**k:None)
    modules(cfg)
    import app.core.model_registry as registry
    class Session:
        model=SimpleNamespace(names={0:'person'});last_diagnostics={}
        def track(self,*args,**kwargs):return SimpleNamespace(boxes=None)
    class Registry:
        def __init__(self,*args):self.person_source=cfg['production']['person_model']
        def load(self,*args):pass
        def new_detection_session(self):return Session()
        def _read_names(self,model):return model.names
        def yolo_predict_kwargs(self):return {}
    class Capture:
        def __init__(self,*args):pass
        def isOpened(self):return True
        def get(self,key):return {5:25.,3:640,4:480,7:100.}.get(key,0.)
        def set(self,*args):pass
        def read(self):return True,np.zeros((480,640,3),np.uint8)
        def release(self):pass
    monkeypatch.setattr(registry,'ModelRegistry',Registry);monkeypatch.setattr(replay.cv2,'VideoCapture',Capture)
    replay.run(cfg)
    packets=list(read_jsonl_gz(det_path(cfg,'demo_0.mp4')))[1:]
    assert len(packets)==3 and packets[1]['production_result'] is None
    assert [p['fsm_observed_ms'] for p in packets]==[100000.,100400.,101000.]
    assert [p['source_sequence'] for p in packets]==[1,3,6]
    assert packets[-1]['observed_processing_started_epoch_s']==1001.
