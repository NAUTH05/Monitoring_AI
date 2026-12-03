"""Apply explicit benchmark settings inside an isolated native-worker trial."""
import argparse
import runpy
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mai_bench.common import load_config
from mai_bench.production import settings_for,modules
from mai_bench.provenance import repo_root

parser=argparse.ArgumentParser()
parser.add_argument('--config',required=True)
args,remaining=parser.parse_known_args()
cfg=load_config(args.config)
settings=settings_for(cfg)
Settings,_=modules(cfg)
# Only this short-lived benchmark subprocess sees the override.
Settings.from_env=classmethod(lambda cls:settings)
script=repo_root(cfg)/'ai-cam/scripts/benchmark_intrusion_runtime.py'
sys.argv=[str(script),*remaining]
runpy.run_path(str(script),run_name='__main__')
