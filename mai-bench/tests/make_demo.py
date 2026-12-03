"""Small deterministic SYNTHETIC / NOT FOR PUBLICATION pipeline fixture."""
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pandas as pd
import yaml
from mai_bench.common import load_config,det_path
from mai_bench.production import ProductionAdapter
from mai_bench.provenance import git,replay_fingerprint


def main(root):
    root=Path(root).resolve()
    if (root/'config.yaml').exists():raise FileExistsError('Choose a new demo folder')
    (root/'data/videos').mkdir(parents=True,exist_ok=True)
    (root/'data/roi.json').write_text(json.dumps([[.25,.25],[.75,.25],[.75,.75],[.25,.75]]))
    cfg=yaml.safe_load((Path(__file__).resolve().parents[1]/'config.example.yaml').read_text())
    repo=Path(__file__).resolve().parents[2]
    cfg['production']['repo']=str(repo)
    cfg['production']['expected_commit']=git(repo,'rev-parse','HEAD')
    cfg['production']['person_model']=str(repo/'ai-cam/models/intrusion/person_model.pt')
    cfg['production']['pose_model']=str(repo/'ai-cam/models/intrusion/yolov8n-pose.pt')
    cfg['production']['policy']={'sensitivityProfile':'NORMAL','processingFps':5}
    cfg['compatibility']['receipt']=str(Path(__file__).resolve().parents[1]/'compatibility.json')
    cfg['project']={'run_id':'synthetic-smoke-v2','out_dir':'runs/demo','data_kind':'SYNTHETIC'}
    cfg['eval'].update(bootstrap=30,tau_grid=[.1,.2],td_grid_ms=[300,1000])
    rows=[]; labels=[]
    for i,split in enumerate(['val','val','test','test']):
        name=f'demo_{i}.mp4'
        (root/'data/videos'/name).touch()
        rows.append([name,f'session-{i}',split,'synthetic-cam','data/roi.json',True])
        labels.append([name,1,2.,6.,'chan_ro',1])
    pd.DataFrame(rows,columns=['video','phien','split','camera_id','roi_file','annotations_complete']).to_csv(root/'data/videos.csv',index=False)
    pd.DataFrame(labels,columns=['video','event_id','t_start_s','t_end_s','tang','so_nguoi']).to_csv(root/'data/labels.csv',index=False)
    pd.DataFrame(columns=['video','t_start_s','t_end_s','tang']).to_csv(root/'data/negatives.csv',index=False)
    (root/'config.yaml').write_text(yaml.safe_dump(cfg,sort_keys=False),encoding='utf-8')
    cfg=load_config(str(root/'config.yaml'))
    for row in rows:
        record=dict(zip(['video','phien','split','camera_id','roi_file','annotations_complete'],row))
        adapter=ProductionAdapter(cfg,[[.25,.25],[.75,.25],[.75,.75],[.25,.75]],640,480,{0:'person'})
        meta={'schema_version':2,'video':row[0],'w':640,'h':480,'f':5,'fps_src':25,'duration_s':10.,
              'class_names':{0:'person'},'effective_config':adapter.effective_config,'data_kind':'SYNTHETIC',
              'input_fingerprint':replay_fingerprint(cfg,record)}
        with gzip.open(det_path(cfg,row[0]),'wt',encoding='utf-8') as fh:
            fh.write(json.dumps({'meta':meta})+'\n')
            for k in range(50):
                t=k/5
                tracked=[{'track_id':1,'box':[200,200,300,300],'confidence':.9,'class_id':0}] if 2<=t<=6 else []
                fh.write(json.dumps({'k':k,'t':t,'ti':0.,'tracked':tracked,'tr':[[1,200,200,300,300,.9]] if tracked else [],
                                    'fsm_observed_ms':t*1000})+'\n')
    print(f'SYNTHETIC / NOT FOR PUBLICATION: {root}/config.yaml')


if __name__=='__main__':main(sys.argv[1] if len(sys.argv)>1 else 'demo')
