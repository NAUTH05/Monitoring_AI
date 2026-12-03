"""Content-addressed provenance. Configuration secrets never enter artifacts."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from . import __version__

SOURCE_PATHS = ["ai-cam/app/tasks/intrusion/" + f + ".py" for f in ("task", "state", "geometry", "association")]
SOURCE_PATHS += ["ai-cam/app/core/" + f + ".py" for f in ("camera_worker", "stream_manager", "model_registry", "pose_tracking", "camera_config", "capture", "frame_buffer")]
SOURCE_PATHS += ["ai-cam/app/config.py", "backend/prisma/schema.prisma", "backend/src/services/telegram/telegram.dispatcher.ts"]
SOURCE_PATHS += ["ai-cam/app/core/benchmark.py", "backend/src/services/telegram/telegram.evidence.ts"]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True, stderr=subprocess.DEVNULL).strip()


def repo_root(cfg=None):
    value = (cfg or {}).get("production", {}).get("repo") or os.getenv("MAI_REPO")
    candidate=Path(value) if value else None
    root = ((Path(cfg["_base"])/candidate).resolve() if cfg and candidate and not candidate.is_absolute()
            else candidate.resolve() if candidate else Path(__file__).resolve().parents[2])
    if not (root / "ai-cam/app/tasks/intrusion/task.py").is_file():
        raise ValueError("MonitoringAI dev repository is required; compatibility cannot be skipped")
    expected = (cfg or {}).get("production", {}).get("expected_commit")
    if expected and git(root, "rev-parse", "HEAD") != expected:
        raise ValueError("Repository commit differs from production.expected_commit")
    return root


def source_hashes(root):
    return {f: sha256(root/f) for f in SOURCE_PATHS}


def benchmark_hashes():
    base = Path(__file__).resolve().parents[1]
    return {str(f.relative_to(base)).replace('\\', '/'): sha256(f)
            for folder in ('mai_bench', 'tests', 'scripts')
            for f in sorted((base/folder).glob('*.py'))}


def replay_fingerprint(cfg, row):
    """Bind inference inputs and native decision code; never upgrade old caches."""
    from .common import p
    from .production import settings_for
    settings=settings_for(cfg)
    return {'source_hashes': source_hashes(repo_root(cfg)),
            'adapter_sha256': sha256(Path(__file__).with_name('production.py')),
            'replay_sha256': sha256(Path(__file__).with_name('replay.py')),
            'video_sha256': sha256(p(cfg, cfg['data']['videos_dir'])/row['video']),
            'roi_sha256': sha256(p(cfg, row['roi_file'])),
            'production_contract': clean(cfg.get('production', {})),
            'replay_contract': clean(cfg.get('replay', {})),
            'inference_settings':{key:str(getattr(settings,key)) for key in
                                  ('device','use_fp16','prefer_tensorrt','pose_keypoint_conf','person_model_path','pose_model_path')},
            'mapped_inputs': {key:sha256(p(cfg, row[key])) for key in ('camera_config_file','cadence_csv')
                              if row.get(key) and str(row[key])!='nan'}}


def verify_cache(cfg, row):
    from .common import det_path, read_jsonl_gz
    meta = next(read_jsonl_gz(det_path(cfg, row['video'])))['meta']
    if meta.get('input_fingerprint') != replay_fingerprint(cfg, row):
        raise ValueError('Replay source/model/input provenance changed or is missing; replay into a new run')
    if cfg['project']['data_kind'] != 'SYNTHETIC':
        model = Path(meta['model'])
        if not model.is_file() or sha256(model) != meta.get('checkpoint_sha256'):
            raise ValueError('Actual selected checkpoint changed after replay')
        for key, record in meta.get('configured_checkpoints', {}).items():
            configured = cfg['production'].get(key)
            if not configured or str(p_path(cfg, configured)) != record['path'] or sha256(record['path']) != record['sha256']:
                raise ValueError('Configured checkpoint changed after replay')
    return meta


def p_path(cfg, value):
    from .common import p
    return p(cfg, value).resolve()


def clean(value):
    if isinstance(value,Path):return str(value)
    if isinstance(value, dict):
        return {k: ("<REDACTED>" if any(s in k.lower() for s in ("password", "secret", "token", "db_url", "dsn", "api_key", "access_key", "credential", "source_url")) else clean(v))
                for k,v in value.items() if not k.startswith("_")}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, str) and "://" in value:
        return "<REDACTED_URL>"
    return value


def manifest(cfg, command, extra=None):
    from .common import p, videos
    root = repo_root(cfg)
    packages = {}
    for name in ("torch", "ultralytics", "opencv-python", "numpy", "pandas", "scipy", "PyYAML", "psycopg", "psycopg2-binary", "pytest"):
        try: packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: packages[name] = None
    models = {}
    for key in ("person_model", "pose_model"):
        name = cfg.get("production", {}).get(key)
        if name:
            path = p(cfg, name)
            models[key] = {"path": str(path.resolve()), "sha256": sha256(path) if path.is_file() else None}
    datasets = []
    for row in (videos(cfg).to_dict("records") if p(cfg,cfg["data"]["videos_csv"]).is_file() else []):
        path = p(cfg, cfg["data"]["videos_dir"]) / row["video"]
        datasets.append({**clean(row), "sha256": sha256(path) if path.is_file() else None,
                         "roi_sha256": sha256(p(cfg, row["roi_file"]))})
    bench = Path(__file__).resolve().parent
    code = benchmark_hashes()
    cuda = {"status": "NOT MEASURED"}
    try:
        import torch
        cuda = {"available": torch.cuda.is_available(), "runtime": torch.version.cuda,
                "device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"}
    except ImportError:
        pass
    result = {"schema_version": 2, "run_id": cfg["project"].get("run_id", Path(cfg["project"]["out_dir"]).name),
              "data_kind": cfg["project"].get("data_kind", "UNVERIFIED"), "command": command,
              "repo_sha": git(root, "rev-parse", "HEAD"), "repo_branch": git(root, "branch", "--show-current"),
              "repo_dirty": bool(git(root, "status", "--porcelain")), "source_hashes": source_hashes(root),
              "benchmark_version": __version__, "benchmark_commit": git(root, "log", "-1", "--format=%H", "--", "mai-bench"),
              "benchmark_source_hashes": code, "model_checkpoints": models, "datasets": datasets,
              "config": clean(cfg), "environment": {"python": sys.version, "platform": platform.platform(), "packages": packages, "cuda": cuda},
              "clock_offsets": cfg.get("live", {}).get("clock_offsets", {"status": "NOT MEASURED"}), **(extra or {})}
    result["annotation_files"]={key:sha256(p(cfg,name)) if p(cfg,name).is_file() else None
                                 for key,name in cfg["data"].items() if key.endswith("_csv")}
    result['camera_exports'] = {str(name): sha256(p(cfg, name)) for row in
                               (videos(cfg).to_dict('records') if p(cfg,cfg['data']['videos_csv']).is_file() else [])
                               for name in [row.get('camera_config_file')] if name and str(name)!='nan'}
    deployment = cfg.get('production', {}).get('deployment_export')
    if deployment:
        result['deployment_export'] = {'path': str(p(cfg, deployment).resolve()), 'sha256': sha256(p(cfg, deployment)),
                                       'snapshot':clean(json.loads(p(cfg,deployment).read_text(encoding='utf-8')))}
    from dataclasses import asdict
    from .production import settings_for
    result['effective_benchmark_settings']=clean(asdict(settings_for(cfg)))
    try:
        distribution=importlib.metadata.distribution("ultralytics")
        tracker=next(distribution.locate_file(f) for f in distribution.files if str(f).replace('\\','/').endswith('cfg/trackers/bytetrack.yaml'))
        import yaml
        result["tracker"]={"path":str(tracker),"sha256":sha256(tracker),"parameters":yaml.safe_load(tracker.read_text(encoding='utf-8'))}
    except (StopIteration,importlib.metadata.PackageNotFoundError):
        result["tracker"]={"status":"NOT AVAILABLE"}
    digest = hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()
    result["manifest_id"] = digest
    return result


def write_manifest(cfg, command, extra=None):
    from .common import out_dir
    result = manifest(cfg, command, extra)
    path = out_dir(cfg, "provenance") / f"{command}-{result['manifest_id'][:16]}.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return result
