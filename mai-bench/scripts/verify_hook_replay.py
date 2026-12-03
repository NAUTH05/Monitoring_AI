"""Re-evaluate closed native-worker logs against the actual IntrusionTask.

Only recorded upstream inference diagnostics are carried through. All task
outputs, including derived diagnostics, states and event emission, are recomputed.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mai_bench.common import load_config,read_jsonl_gz
from mai_bench.production import ProductionAdapter
from mai_bench.provenance import manifest,sha256,source_hashes,repo_root


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-c','--config',required=True)
    parser.add_argument('--log-dir',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    a=parser.parse_args()
    if a.output.exists():raise FileExistsError('Choose a new verification artifact')
    cfg=load_config(a.config);sessions=[]
    for file in sorted(a.log_dir.rglob('*.jsonl.gz')):
        records=list(read_jsonl_gz(file));frames=[r for r in records if r['type']=='frame']
        if not frames:raise ValueError('Session contains no task inputs')
        header=records[0]
        if header.get('provenance',{}).get('source_hashes')!=source_hashes(repo_root(cfg)):
            raise ValueError('Runtime source differs from recorded session')
        first=frames[0];roi=[[p['x'],p['y']] for p in first['result']['roi']]
        adapter=ProductionAdapter(cfg,roi,first['width'],first['height'],first['class_names'])
        for index,row in enumerate(frames):
            if adapter.effective_config!=row['effective_config']:raise ValueError('Split sessions when policy changes')
            diagnostics={key:row['result']['diagnostics'][key] for key in ('yolo_detections','yolo_speed_ms') if key in row['result']['diagnostics']}
            packet={'tracked':row['tracked'],'fsm_observed_ms':row['fsm_observed_ms'],'yolo_diagnostics':diagnostics}
            if adapter.process(packet)!=row['result']:raise ValueError(f'Native task output differs at frame {index} in {file.name}')
        close=records[-1]
        if close['type']!='logger_health' or close['dropped'] or close['write_errors']:raise ValueError('Incomplete logger session')
        sessions.append({'log_file':str(file.resolve()),'sha256':sha256(file),'camera':first['camera_id'],'frames':len(frames),
                         'dropped':close['dropped'],'status':'PASS'})
    if not sessions:raise ValueError('No closed native-worker log files')
    result={'provenance':manifest(cfg,'native-hook-replay-equivalence'),'sessions':sessions,
            'total_frames':sum(s['frames'] for s in sessions),'status':'PASS'}
    a.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({'status':'PASS','sessions':len(sessions),'total_frames':result['total_frames']}))


if __name__=='__main__':main()
