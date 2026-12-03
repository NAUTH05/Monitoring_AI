from copy import deepcopy
from pathlib import Path
import importlib.util
import json

import pandas as pd
import pytest

from mai_bench.common import load_config
from mai_bench.check import validate
from mai_bench.production import baseline_label
from mai_bench.report import run,tune
from mai_bench.rules import production_alerts,run as rules


def make(tmp_path):
    path=Path(__file__).parent/'make_demo.py'
    spec=importlib.util.spec_from_file_location('demo_fixture',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module.main(str(tmp_path/'synthetic'))
    return load_config(str(tmp_path/'synthetic/config.yaml'))


def test_synthetic_pipeline_determinism_and_manuscript_mapping(tmp_path,monkeypatch):
    cfg=make(tmp_path)
    # The test suite's own final receipt is not available until session finish.
    import mai_bench.report as report
    monkeypatch.setattr(report,'validate',lambda cfg:validate(cfg,require_receipt=False))
    rows=pd.read_csv(Path(cfg['_base'])/'data/videos.csv').to_dict('records')
    a=production_alerts(cfg,rows[0]['video'],rows[0]);b=production_alerts(cfg,rows[0]['video'],rows[0])
    assert a==b and len(a)==1
    rules(cfg);selection=tune(cfg);result=run(cfg)
    assert result['publication_status']=='SYNTHETIC / NOT FOR PUBLICATION'
    out=Path(cfg['_base'])/'runs/demo/report'
    assert {f'table{n}_{name}.csv' for n,name in [(3,'dataset'),(4,'event_results'),(5,'stratified'),(6,'hypotheses'),(7,'operational'),(8,'scalability')]} <= {f.name for f in out.iterdir()}
    assert len(json.loads((out/'evidence-map.json').read_text()))>20
    first=(out/'selection.json').read_text();tune(cfg)
    second=json.loads((out/'selection.json').read_text())
    assert json.loads(first)['selected']==second['selected']
    assert 'test' not in selection['validation_cache_hashes']
    deterministic=['table4_event_results.csv','table5_stratified.csv','mcnemar_holm.csv']
    before={file:(out/file).read_bytes() for file in deterministic}
    run(cfg)
    assert before=={file:(out/file).read_bytes() for file in deterministic}


def test_split_leakage_missing_annotations_and_baseline_provenance(tmp_path):
    cfg=make(tmp_path)
    path=Path(cfg['_base'])/'data/videos.csv';table=pd.read_csv(path)
    table.loc[1,'phien']=table.loc[2,'phien'];table.to_csv(path,index=False)
    with pytest.raises(ValueError,match='leakage'):validate(cfg,require_receipt=False)
    table.loc[1,'phien']='restored';table['annotations_complete']=False;table.to_csv(path,index=False)
    cfg['project']['data_kind']='EMPIRICAL'
    with pytest.raises(ValueError,match='complete'):validate(cfg,require_receipt=False)
    assert baseline_label(cfg,table.to_dict('records'))=='DEV_DECLARED'
    cfg['production']['baseline_origin']='CAMERA_EXPORT'
    with pytest.raises(ValueError,match='exported'):baseline_label(cfg,table.to_dict('records'))
