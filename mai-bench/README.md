# MAI-BENCH 0.2 — versioned MonitoringAI evaluation

This toolkit measures the checked-out **dev** implementation through its actual
`IntrusionTask`, not an independent bbox/FSM approximation. Keep the repository
commit, source digests, model hashes, tracker YAML, configuration, dataset splits
and clock metadata with every run. The current compatibility target starts at
`ade038b8da08120b9fc82232a5dec7114429bab8`; optional instrumentation changes are
also hashed. A different commit requires explicit configuration and equivalence
validation. No database migration, camera edit or model replacement is required.

## Layout and installation

```text
Monitoring_AI/
  ai-cam/                  deployed code and model weights
  backend/                 Prisma schema and delivery implementation
  mai-bench/
    mai_bench/             toolkit
    tests/                 strict compatibility and regression tests
    config.example.yaml    version 2 configuration
    config.yaml            local configuration (ignored)
    data/                  local video lists, labels, ROI and logs (ignored)
    runs/                  generated artifacts (ignored)
    docs/                  audit and versioned Word guide
```

Use the same Python, PyTorch, Ultralytics and OpenCV versions as AI-Cam. Add the
scientific dependencies to a dedicated benchmark environment; do not upgrade a
running inference environment merely to install a benchmark.

Windows PowerShell:

```powershell
cd C:\Work\PROJECTS\monitoringAI\mai-bench
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Install the exact deployed torch/ultralytics/opencv versions and CUDA build.
Copy-Item config.example.yaml config.yaml
$env:MAI_REPO = (Resolve-Path ..).Path
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe -m mai_bench check -c config.yaml
```

Linux equivalents:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export MAI_REPO="$(realpath ..)"
.venv/bin/python -m pytest tests -q
.venv/bin/python -m mai_bench check -c config.yaml
```

Set `production.repo`, checkpoint paths and `expected_commit` deliberately.
`check` needs a valid local dataset manifest and the receipt produced by the
entire test suite. Missing repositories, skipped tests, failures or changed
source hashes fail compatibility. The historical tool's default run skipped
33 tests; supplying the real repo exposed 31 failures. Those runs were not passes.

## Five-minute demonstration

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe tests/make_demo.py demo
.\.venv\Scripts\python.exe -m mai_bench check -c demo/config.yaml
.\.venv\Scripts\python.exe -m mai_bench rules -c demo/config.yaml
.\.venv\Scripts\python.exe -m mai_bench tune -c demo/config.yaml
.\.venv\Scripts\python.exe -m mai_bench report -c demo/config.yaml
```

Use a new demo directory when repeating. This fixture contains synthetic tracked
boxes and placeholder video files. It tests rule/statistical/report plumbing,
not neural-network accuracy, hardware performance or live delivery.
**SYNTHETIC / NOT FOR PUBLICATION** appears in the report and plot. Never copy
these values into either paper.

## Deployed policies and research rules

`production.policy` records the deployed-task policy explicitly. LEGACY uses
the actual pose model and confident knees/ankles; NORMAL and CUSTOM use actual
bbox overlap; HIGH also retains reliable observations, motion entry, short gaps,
fast confirmation and identity continuity. Rider mode keeps motorcycle/bicycle
classes from checkpoint metadata. A person-only checkpoint has no invented
vehicle capability. Models are shared; trackers are private to each stream.

`fsm` records **historical manuscript-4b** parameters. C0–C5 always mean those
research variants: C0 new ID; C1 one-frame overlap; C2 original dwell persistence;
C3 reset entering dwell; C4 bbox bottom-center; C5 bbox/foot hybrid. They do not
change production algorithms and are never silently upgraded to current dev.
Use identical detector caches when comparing these research rules.

The actual task is reported as `DEV_DECLARED` until camera configuration and
camera-to-video identity are evidenced. `C2_default` is reserved for
`production.baseline_origin: CAMERA_EXPORT` with a `camera_config_file` for each
video. Each export must contain `origin: READ_ONLY_CAMERA_EXPORT`, `repo_sha`,
`camera_id`, `intrusion_config`, and `source_mapping_verified: true`. Do not set
that flag without verifying the source. Saved configuration is distinct from
observed runtime behavior; a read-only DB export alone proves no actual FPS.

## Full scientific workflow

1. Freeze dev SHA and models. Archive environment versions, model/ROI hashes,
   camera exports and notification schema. Never substitute main. Record measured
   clock offsets and uncertainty for recorder, AI-Cam and backend. API/database
   credentials belong in environment variables, not tracked YAML or reports.
2. Collect authorized clips from at least two camera positions and separate
   sessions. `record --src ... --out ... --minutes ...` records encoded-video
   time and decoded-frame arrival wall/monotonic clocks. Arrival is not sensor
   exposure time. Camera/source FPS, capture FPS, target inference
   FPS, measured inference FPS, preview FPS and recording FPS are different.
3. Create `videos.csv` with `video,phien,split,camera_id,roi_file,annotations_complete`.
   Splits are train/val/test by session; exploratory footage is separate.
   Export normalized ROI polygons from the existing module configuration.
   Additional columns are `frames_csv`, `cadence_csv`, `camera_config_file`.
4. Annotate physical intrusion intervals independently of the tested rule.
   Use `label -c config.yaml --video clip.mp4 --annotator A` and annotator B on
   the agreed shared cohort. Preserve `labels_A.csv`, `labels_B.csv`, adjudicated
   `labels.csv`, negative intervals and coverage records. Do not count an empty
   label file as evidence of no intrusion. Mark `annotations_complete: true`
   only after adjudication, including negative-only videos.
5. Compute Cohen kappa on explicitly jointly reviewed video coverage; document
   window size, cohort duration, positive prevalence and number of annotators.
   Set `data.review_coverage_csv` to a CSV with
   `video,annotator,t_start_s,t_end_s`, then run
   `kappa -c config.yaml --a A --b B`. This includes jointly reviewed negative-only
   videos and never invents five seconds of negative coverage after an event.
   At least 20% shared annotation and kappa >=.8 are the paper's planned targets,
   not achieved measurements. Resolve disagreements before final evaluation.
6. Set `project.data_kind: EMPIRICAL` only for complete real annotations. Run
   tests and `check`, then `replay`. Raw cache v2 retains classes, full pose
   keypoints, confidence, IDs, source sequence, PTS, FSM timestamps and diagnostics.
7. Run `rules`, then `tune` on validation only. `selection.json` freezes chosen
   historical parameters and validation-cache/label hashes. `report` refuses a
   changed freeze. Never tune on the final test split.
8. Collect optional instrumented logs and bounded read-only DB data for the
   same explicit camera/time cohort. Record resource and camera-scale trial
   intervals. Run `live`, `collect`, then `report`.
9. Inspect missing evidence before touching manuscript 4a. Keep placeholders
   where validation is incomplete. Original 4a/4b DOCX files remain unchanged.
   Theoretical hypotheses require the assumptions described in the audit;
   fast entry, pose contact and ID recovery invalidate several old equivalences.

## Cadence and timestamps

`replay.mode: fixed_cadence_offline` samples presentation timestamps at the
explicit target rate. FSM time is video presentation time. Offline inference
duration is recorded separately and cannot be advertised as live throughput.

`observed_cadence` requires a per-video `cadence_csv` with
`source_frame_index,t_video_s,capture_monotonic_s,processing_started_epoch_s,source_sequence,stale`.
The mapping must come from measured logs and video alignment. A capture sequence
is not automatically a recorder frame number. Stale samples never advance the
task/FSM; omitted samples model frames not processed by the scheduler. This mode
re-evaluates the actual task on the mapped visual observations. It cannot recover
unknown network/decode delays or unrecorded images.

## Optional live instrumentation

Current dev worker signatures are instrumented directly. Do not apply the old
patch to an unrelated revision. The regenerated patch is for the recorded base
only; the checked-out code already contains it. Disabled mode never imports
the benchmark package or retains tracking results for logging.

Generate a run manifest (`check` creates one under the configured run's
`provenance/` folder), then explicitly enable:

```powershell
$env:PYTHONPATH = (Resolve-Path .).Path
$env:MAI_BENCH_ENABLED = 'true'
$env:MAI_BENCH_LOG_DIR = 'D:\mai-logs\run-001'
$env:MAI_BENCH_MANIFEST = 'D:\runs\run-001\provenance\check-HASH.json'
# Restart the user's AI-Cam service using its normal service command.
```

On Linux use `export NAME=value`. The hook uses one bounded 512-record queue per
worker, never writes images and does not change decisions. Logs include capture
epoch/monotonic clocks, actual task time, processing clocks, annotation/encoding
times, source sequence, per-camera target, skipped/stale counters, raw task inputs,
decisions, confirmation timestamps and AI/backend event ID mappings. A final
`logger_health` records dropped samples and write failures. Collect closed log
files; missing shutdown records or drops invalidate completeness claims.

Rollback: unset `MAI_BENCH_ENABLED`, `MAI_BENCH_LOG_DIR` and
`MAI_BENCH_MANIFEST`, then restart normally. No model/database/config rollback
is needed. From the `mai-bench` directory, inspect
`git -C .. apply --reverse --check mai-bench/patches/camera_worker.patch` first;
remove `--check` only when deliberately removing this instrumentation. Never force it
against another revision. Log folders may be retained for reproducibility.

Measure overhead with `scripts/benchmark_hook_overhead.py`; it runs paired
on/off native capture/inference/JPEG workloads, in alternating order. Short
trials do not establish full scalability. Do not run other GPU benchmarks
concurrently. The paper's Table 8 needs five independent ten-minute trials at
each intended camera count, with original resolution/recording quality retained.
Use `monitor --tag ...` for CPU/RAM/GPU logs and record `scale.csv` intervals.

## PostgreSQL, evidence and Telegram

`collect --since ISO --until ISO` uses a read-only transaction and explicit
dataset camera IDs (or `live.camera_ids`). Set `MAI_BENCH_READONLY_DSN`; use a
read-only database role. psycopg 3 is preferred; psycopg2 is supported for the
existing AI-Cam environment. No historical evidence is opened unless
`live.inspect_evidence: true` is configured for the evaluation cohort.

Outputs retain `events_db.csv`, `deliveries_db.csv` and `evidence_db.csv` separately.
Prisma's `media_outcome` values mean PHOTO_SENT, TEXT_ONLY_SENT, PHOTO_PENDING
or PHOTO_FAILED. **SENT + PHOTO_FAILED means text fallback, not photo success.**
Unknown media outcomes remain unknown. Photo rates use explicitly documented
delivery-row/photo-requested denominators; multi-recipient outcomes are not
silently converted to event success. Telegram acknowledgement does not prove
that a human read the message.

Evidence metadata, file/object existence, byte readability and decodability are
separate fields. Local roots are canonicalized; traversal and symlink escapes
are rejected. MinIO reads use the configured endpoint/bucket and credentials
named by environment variables (`pip install minio` when used). No database URL
can select a network host; URL-derived paths are only resolved through configured
storage. Read sizes and image dimensions are bounded.

Live latency requires measured `recorder_s,aicam_s,backend_s,measured_at,
uncertainty_ms` offsets. Core latency is GT entry to backend persistence;
Telegram latency is persistence to API acknowledgement per delivery; E2E is GT
entry to that acknowledgement. Event construction time is not rule confirmation.
Missing offsets/mappings stay NOT MEASURED. Match by the assigned ground-truth
event ID, not the earliest overlapping label.

Declare `live.gt_time_reference`. The recorder produces `decoded_frame_arrival`;
that reference omits unknown sensor/network/decode delay. Actual E2E remains
NOT MEASURED unless independently calibrated GT mappings justify
`synchronized_external_ground_truth`. Correct clock offsets alone do not measure
capture delay. Live FPS uses processing monotonic time and separates logger
sessions; historical epoch-only logs require a clock-stability check.

## Metrics and manuscript exports

TP is a uniquely matched physical intrusion; FN is an unmatched intrusion;
FA is an unmatched alert outside eligible intrusion intervals; DUP is an extra
alert for an already matched intrusion. Paper precision is TP/(TP+FA), strict
operational precision is TP/(TP+FA+DUP), recall is TP/(TP+FN), and F1 uses the
paper convention. Duplicate alert records and duplicate GT IDs are errors.
Negative-only sessions must contribute exposure and cluster bootstrap sampling.
Undefined denominators remain null, not invented zero accuracy.
`dup_per_intrusion` divides DUP by all GT episodes; `dup_per_tp` separately
describes duplicates per matched episode. They have different denominators.

| Manuscript 4a location | Artifact |
|---|---|
| Table 3 dataset | table3_dataset.csv |
| Table 4 event results | table4_event_results.csv |
| Table 5 stratified results | table5_stratified.csv |
| Table 6 hypothesis validation | table6_hypotheses.csv |
| Table 7 operational latency/delivery | table7_operational.csv |
| Table 8 scalability | table8_scalability.csv |
| Figure 2 validation PR | fig2_validation_pr.png |
| Figure 3 field example | human privacy review required |

`evidence-map.json` links locations and metrics to result files/hashes, source
datasets, run ID, code commit and calculation method. `missing-evidence.md`
lists unresolved measurements. Figure 3 candidates must be reviewed for all
faces and identifying details; a top-of-box blur does not certify privacy.

## Troubleshooting

- No compatibility receipt: run the whole suite; partial/skipped tests cannot
  authorize compatibility. Missing pandas/scipy means setup is incomplete.
- Source/commit drift: choose the correct dev checkout and rerun tests; do not
  relabel stale outputs as current.
- Old bbox cache: replay with v2 inputs. Pose joints and vehicle classes cannot
  be recovered from old track/bbox/confidence rows.
- Changed policy/cache/validation data: use a new run directory and retune on val.
  Cache headers also bind source/adapter hashes, source-video and ROI hashes,
  mapped cadence, camera exports and the actual selected checkpoint (including
  TensorRT engines). Regenerate stale caches; never copy a current manifest onto
  an old inference run.
- No labels or incomplete review: use UNLABELLED; scientific accuracy stays null.
- Logger unavailable: check the explicit enable flag, manifest path and package
  import path. Inspect dropped/write-error/close counters before using logs.
- No photo outcome: report unknown; do not infer success from SENT or log regex.
- Missing live clocks/logs: do not add offline percentiles to async delivery
  percentiles and call the sum measured E2E latency.

See `docs/compatibility-audit.md` for executed commands, measured short trials,
source-level evidence, manuscript assumptions and outstanding scientific work.
