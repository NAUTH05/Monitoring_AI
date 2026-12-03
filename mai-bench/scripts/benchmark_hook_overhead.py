"""Paired physical hook on/off trials over native camera workers, not simulation."""
import argparse
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mai_bench.common import load_config
from mai_bench.provenance import write_manifest,repo_root


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-c','--config',required=True)
    parser.add_argument('--videos',nargs=2,required=True,type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seconds',type=float,default=10)
    parser.add_argument('--repeats',type=int,default=3)
    a=parser.parse_args()
    if a.output.exists():raise FileExistsError('Use a new output file')
    cfg=load_config(a.config)
    cfg=deepcopy(cfg)
    cfg['production']['policy']={'sensitivityProfile':'HIGH','riderAware':True,'processingFps':8}
    cfg['production']['explicit_thresholds']=[]
    # Paths are resolved before passing the config to another process.
    from mai_bench.common import p
    for key in ('repo','person_model','pose_model'):
        cfg['production'][key]=str(p(cfg,cfg['production'][key]).resolve())
    manifest=write_manifest(cfg,'hook-overhead',{'scope':'paced local video capture + native inference + JPEG; no backend/evidence IO',
        'camera_mapping':{str(i):str(v.resolve()) for i,v in enumerate(a.videos)}})
    root=repo_root(cfg); task=a.output.resolve().parent/a.output.stem;task.mkdir(parents=True)
    header=task/'manifest.json';header.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    import yaml
    trial_config=task/'trial-config.yaml';trial_config.write_text(yaml.safe_dump({k:v for k,v in cfg.items() if not k.startswith('_')}),encoding='utf-8')
    trials=[]
    for i in range(a.repeats):
        for enabled in ([False,True] if i%2==0 else [True,False]):
            label=f'{i}-'+('enabled' if enabled else 'disabled')
            result=task/(label+'.json')
            env=dict(os.environ)
            env['PYTHONPATH']=str(root/'mai-bench')+os.pathsep+env.get('PYTHONPATH','')
            env['MAI_BENCH_ENABLED']='true' if enabled else 'false'
            env['MAI_BENCH_MANIFEST']=str(header)
            env['MAI_BENCH_LOG_DIR']=str(task/'logs'/label)
            command=[sys.executable,str(Path(__file__).with_name('native_runtime_trial.py')),'--config',str(trial_config),
                     *map(str,a.videos),'--seconds',str(a.seconds),'--rates','8','--output',str(result)]
            completed=subprocess.run(command,cwd=root/'ai-cam',env=env,capture_output=True,text=True)
            (task/(label+'.log')).write_text(completed.stdout+completed.stderr,encoding='utf-8')
            if completed.returncode:raise RuntimeError(f'Benchmark failed: {label}; inspect its log')
            run=json.loads(result.read_text())['runs'][0]
            trials.append({'trial':i,'enabled':enabled,'cameras':run['cameras'],'gpu_memory':run['models']['gpu_memory']})
            print(json.dumps({'trial':i,'enabled':enabled,'fps':[c['measured_fps'] for c in run['cameras']]}),flush=True)
    a.output.write_text(json.dumps({'provenance':manifest,'trials':trials,'interpretation':'Exploratory short paired overhead trials, not manuscript Table 8 scalability'},indent=2),encoding='utf-8')


if __name__=='__main__':main()
