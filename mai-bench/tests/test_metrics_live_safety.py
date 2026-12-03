import gzip
import io
import json
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
from PIL import Image

from mai_bench.evidence import storage_key,inspect_evidence
from mai_bench.hook import FrameLogger
from mai_bench.live import delivery_summary,SQL_DELIV,SQL_EVENTS
from mai_bench.metrics import match,scores,bootstrap_f1,mcnemar


def test_match_unique_ground_truth_duplicates_and_zero_f1():
    lab=pd.DataFrame([["v",1,1.,3.]],columns=["video","event_id","t_start_s","t_end_s"])
    alerts=pd.DataFrame([["v",1.2],["v",1.3],["v",9.]],columns=["video","t_alert_s"])
    result=match(lab,alerts,0)
    assert (result["TP"],result["DUP"],result["FA"],result["FN"])==(1,1,1,0)
    assert scores(result,1)["precision"]==.5
    assert scores(result,1)["precision_strict"]==pytest.approx(1/3)
    assert scores(match(lab,alerts.iloc[:0],0),1)["f1"]==0
    with pytest.raises(ValueError):match(pd.concat([lab,lab]),alerts,0)
    assert mcnemar({("v",1)},{("v",2)},{("v",1),("v",2)})[3]==1


def test_recipient_outcomes_are_not_event_photo_success():
    rows=pd.DataFrame({"delivery_id":["a","b","c","d"],"event_id":["e"]*4,
        "status":["SENT","SENT","PENDING","FAILED"],
        "media_outcome":["PHOTO_SENT","PHOTO_FAILED","PHOTO_PENDING","TEXT_ONLY_SENT"]})
    result=delivery_summary(rows)
    assert result["delivery_denominator"]==4 and result["photo_requested_denominator"]==3
    assert result["photo_success_rate"]==pytest.approx(1/3)
    assert result["human_reading"]=="NOT MEASURED"
    assert "media_outcome" in SQL_DELIV and "camera_id=ANY" in SQL_EVENTS


@pytest.mark.parametrize("reference",["../secret","%2e%2e/secret","%252e%252e/secret","C:/secret","a\\b","http://169.254.169.254/latest/meta-data"])
def test_no_ssrf_or_path_traversal(reference,tmp_path):
    client=Mock()
    result=inspect_evidence(reference,{"type":"minio","bucket":"x","root":str(tmp_path)},client=client)
    assert not result["readable"] and not client.get_object.called


def test_evidence_metadata_existence_readability_and_decode_are_separate(tmp_path):
    (tmp_path/"cam").mkdir();(tmp_path/"cam/x.jpg").write_bytes(b"not an image")
    result=inspect_evidence('/api/aicam-media/cam/x.jpg',{"root":str(tmp_path)},owners=["cam"])
    assert result["file_exists"] and result["readable"] and not result["image_decodable"]
    im=Image.new('RGB',(4,4));im.save(tmp_path/'cam/x.jpg')
    assert inspect_evidence('cam/x.jpg',{"root":str(tmp_path)},owners=["cam"])["image_decodable"]
    assert inspect_evidence('cam/x.jpg',{"root":str(tmp_path)},owners=["other"])["storage_status"]=="OWNER_MISMATCH"


def test_hook_is_bounded_multicamera_flushes_and_preserves_result(tmp_path,monkeypatch):
    monkeypatch.delenv('MAI_BENCH_ENABLED',raising=False)
    assert FrameLogger.from_env("cam") is None
    a,b=FrameLogger(tmp_path,'a',{"manifest_id":"test"},capacity=4),FrameLogger(tmp_path,'b',{"manifest_id":"test"},capacity=4)
    for i in range(500):a.frame({"tw":i,"ti":1})
    b.frame({"tw":1,"ti":2})
    assert a.close() and b.close()
    assert a.dropped>0
    def rows(name):
        with gzip.open(next((tmp_path/name).glob('*.gz')),'rt') as f:return [json.loads(x) for x in f]
    assert rows('a')[-1]['type']=='logger_health'
    assert all(r.get('camera_id')=='b' for r in rows('b'))
    assert a.describe()['queued']==0
