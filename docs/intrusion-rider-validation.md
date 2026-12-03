# Intrusion rider implementation and validation — 2026-12-03

Implemented on `dev`, starting at `ab2085f9c50179f02d94387ed055a1b224578ea1`.
The initial working tree was clean. No service restart, database changes,
camera configuration writes, recording deletion, model download or weight
replacement was performed. All footage use was authorized by the user.

## Confirmed causes and changes

| Finding in the starting source | Implementation |
|---|---|
| `tasks/intrusion/task.py` actually required visible knee/ankle joints. The supplied description of person-model bbox tracking was outdated. Hidden rider legs therefore could not satisfy contact, regardless of person-box overlap. | Preserve the unspecified profile's pose policy; NORMAL/HIGH/CUSTOM use the existing bbox overlap and cached arbitrary polygon masks. The existing COCO person checkpoint supports person, motorcycle and bicycle. |
| `tasks/intrusion/state.py` required three observations AND 1000ms, excluding brief crossings. It also let entering dwell span explicit outside observations and could remain armed without retrying after cooldown. | Optional strong-observation fast confirmation (at least two observations over 200ms); HIGH's ordinary candidate is two/300ms. Reset unconfirmed dwell on outside/long gaps; retry expired cooldown while visible. Use acquisition monotonic timestamps. |
| `core/stream_manager.py` already enforced monotonic config polling; its HTTP request still blocked inference for up to the request timeout. | Preserve cadence; one background HTTP job, one in-flight future, cached valid configuration, malformed response rejection and no worker deletion on outage. Only changed workers receive updates; cameras with no enabled supported modules do not start a fallback intrusion worker. |
| The manager used one wall-clock value before sequential workers and fixed sleeps; status lacked per-camera rate/latency. | Rotate first-served camera, refresh monotonic time per worker, wake at camera deadlines, keep a single inference thread. Capture remains independent with a single latest-frame slot, skipped-frame accounting and a configurable local age cutoff. |
| `core/model_registry.py` loaded model families from global `AI_TASK_NAME`, which can disagree with camera modules. Intrusion lazily loaded pose, but the reverse intrusion-global/ANPR-camera case lacked plate models. | Initialize device without loading global models; load each camera's required family lazily and cache once. Intrusion chooses pose/detect by camera policy. No per-camera neural-network copies. |
| Intrusion already had private `PoseTrackingSession` ByteTrack state. Installed Ultralytics 8.4.142 reuses predictor trackers with `persist=True` and a single non-stream tracker, so ANPR's shared `.track()` still mixed cameras. | Keep intrusion isolation and route ANPR through the same lightweight session adapter. Separate trackers by detected class because ByteTrack association itself is class-agnostic. Preserve original detection/keypoint alignment. OCR, crop validation, voting and normalization are unchanged. |
| Track ID fragmentation started fresh intrusion episodes. Missing detections could contribute stale dwell on reappearance. | Unambiguous short-gap ID recovery using >=.45 bbox IoU, absent-ID exclusion and competing-match rejection. Max two missed processed frames plus time limit (600ms HIGH, 1500ms legacy). Missing positions never add observations or emit events. |
| Real replay found stationary roadside marker hallucinations in the more sensitive box path. | HIGH entry needs observed motion before confirmation. The marker was absent from the reviewed final event frames. |
| Clearing runtime ROI could fall back to a stale inline polygon. A newer event could replace an active evidence recorder without finishing it. | Provider ROI removal is authoritative. Finalize the old camera evidence session before replacing it. Stream-copy recording code and original media are unchanged. |

Source inspection was used directly: GitNexus tools/index were unavailable in
this session, so no graph-derived impact or freshness claims are made.

## Rider association and confidence contract

Person detection is always necessary for new confirmation. Motorcycle/bicycle
detections alone cannot create INTRUSION events. The score uses repeated seated
geometry (person centered above vehicle, reasonable size and bottom location)
plus vehicle movement >=2px and person/vehicle displacement agreement within
max(2px, 30% of vehicle displacement). Ambiguous overlapping bikes are rejected.
Passengers can share a bike while retaining their own human tracks.

`associationScore = 1 - displacement_error / max(2px, vehicle_displacement)`.
It is a geometric agreement score, not a calibrated probability; detector
confidences and ROI overlap remain separate. The central vehicle footprint
removes 15% horizontally, 15% at its top and 10% at its bottom. Only a verified
visible rider may use this footprint to supplement person-box ROI overlap.

A verified pair survives stationary jitter for at most two frames/600ms. An
occluded human remains an uncertain diagnostic (`HUMAN_OCCLUDED`) for the short
association window and contributes zero confirmation observations. The existing
episode can remain active briefly; long extrapolation cannot generate alerts.

HIGH's motion entry requires net displacement >=max(4px, 10% of human bbox
height), with net/path displacement >=.7 over the last second (max 16 samples).
Once confirmed, a human may stop without rearming the episode. This is an
explicit tradeoff: a human first seen stationary may be missed in HIGH.

INTRUSION, existing backend Event/Evidence/Socket.IO/Telegram routes and
authentication are unchanged. Calculated subtype/person/vehicle/association/ROI
fields are stored in the AI-Cam result JSON. The generic backend event contract
is unchanged; it still receives camera attribution, event type, confidence and
image. The legacy camera-level event/evidence grouping remains: simultaneous
violations in one processing result use its first violation as the event's
primary subject. There is no new vehicle-only policy.

## Configuration and CCTV validation

No unspecified camera is opted into new spatial thresholds or higher FPS.
Global default remains 5 FPS. NORMAL opts into bbox with existing thresholds;
CUSTOM uses bbox and explicit overrides. HIGH suggests .28 person confidence,
.10 overlap, two observations, 300ms, fast entry and motion entry. Explicit env
thresholds and per-camera overrides take precedence. HIGH does not change FPS.

For an initial two-camera trial, merge the following into the camera's existing
INTRUSION module config using the existing authenticated Admin/Manager config
endpoint. Preserve `roiPolygon` and every unrelated key; the endpoint replaces
the JSON object. See ai-cam/README.md for the complete API body and options.

```json
{
  "sensitivityProfile": "HIGH",
  "riderAware": true,
  "processingFps": 8,
  "personConfidence": 0.28,
  "roiOverlapThreshold": 0.10,
  "minInsideFrames": 2,
  "dwellMs": 300,
  "fastEntry": true,
  "fastDwellMs": 200,
  "motionEntry": true,
  "debugOverlay": true
}
```

Restart AI-Cam once to run changed code. Runtime settings then propagate on the
normal poll (10s default), plus request/inference time. Watch the existing local
`http://127.0.0.1:8090/status` and preview. Verify a rider entering, a rider
remaining inside, a rider leaving/reentering, a parked motorcycle and a car.
Repeat with two cameras and with a camera disabled during an active session.
Inspect `confirmationReason`, `riderAssociationReason`,
`uncertain_riders`, local frame age, measured FPS and inference p95. Validate
backend evidence/notifications in the user's running environment after opt-in;
they were mocked during this task to avoid writing production events.

New env options: `INTRUSION_SENSITIVITY_PROFILE` (blank preserves legacy),
`INTRUSION_RIDER_AWARE=false`, `INTRUSION_DEBUG_OVERLAY=true`,
`AI_MAX_FRAME_AGE_SECONDS=1`. Inference FPS is bounded to 0.1–30; the source,
capture, preview and recording rates are separate. `WEBCAM_FPS` does not change
the inference cap. Evidence video keeps source stream quality/FPS via FFmpeg
stream copy. Recording FPS is reported as null where it was not measured.

## Reproduction and data

User-authorized directory: `C:\New_System_Content_Folder\Videos\MonitoringAI`.
Four actual MP4s: two daytime and two dark/night clips, approximately five
minutes each, ~25 FPS, 2688x1520 or 2560x1440. Originals were read only.
Benchmarks used an **experimental** normalized rectangle
`[[.25,.3],[.8,.3],[.8,.95],[.25,.95]]`, never a production ROI update.
It denotes a replay test zone, not an assertion that this roadway is restricted.

From `ai-cam/`, examples (use new output filenames; the scripts refuse to replace
existing results):

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe scripts/benchmark_intrusion.py `
  'C:\New_System_Content_Folder\Videos\MonitoringAI\2026-11-30_05-09-09-108640.mp4' `
  'C:\New_System_Content_Folder\Videos\MonitoringAI\2026-11-30_08-48-15-550315.mp4' `
  --roi '[[0.25,0.3],[0.8,0.3],[0.8,0.95],[0.25,0.95]]' `
  --seconds 30 --offset 2 --rates 5,8,10,12,15 --pace `
  --baseline-ref ab2085f9c50179f02d94387ed055a1b224578ea1 `
  --output data/benchmarks/new-replay.json --previews data/benchmarks/new-previews
.\.venv\Scripts\python.exe scripts/benchmark_intrusion_runtime.py `
  'C:\New_System_Content_Folder\Videos\MonitoringAI\2026-11-30_05-09-09-108640.mp4' `
  'C:\New_System_Content_Folder\Videos\MonitoringAI\2026-11-30_08-48-15-550315.mp4' `
  --seconds 20 --rates 8 --output data/benchmarks/new-runtime.json
```

The first harness replays real timestamps, shares weights and interleaves two
private camera trackers. `--baseline-ref` loads the exact original task/state
from Git without checking out or modifying the repository. It excludes backend,
recording and preview IO except optional review snapshots. Without `--pace`,
its reported FPS is offline throughput, not real-time achievement.

The second uses real CaptureThread/LatestFrame/CameraWorker/StreamManager
processing and JPEG annotation, with paced local sources at original source FPS.
Events are counted in memory. It excludes backend/storage/recording IO. This
distinction materially changes sustainable target selection.

For precision/recall/F1, false alerts/hour, latency, category recall and duplicate
counts, supply `--labels labels.json`: a list of `{camera, start_s, end_s,
category}` physical intrusion episodes. `camera` is the exact video path and
times are source seconds. Use disjoint full episodes in the evaluation window;
one-to-one time/camera matching avoids inflated recall from repeated track IDs.
Categories may be pedestrian, rider, occluded_rider or fast_crossing. False
positives cannot be assigned to ground-truth categories, so precision/F1 and
false-alert rate are reported overall; per-category recall is separate.

## Remaining limits

- No ground-truth episode labels were supplied or manufactured. Precision,
  recall, F1, false alerts/hour, rider/fast recall and physical duplicate rates
  remain pending. Higher event count is not proof of better recall.
- Direct detector hallucinations can still cause false alerts when they move
  consistently. No second pose network or blanket vehicle-overlap veto is used:
  full-resolution review showed that an apparent bus-front hit was actually a
  real rider partially hidden behind the bus. Human evidence must be preserved.
- The dark clips did not establish reliable rider recognition. Lighting and
  small/distant human detection remain model/data limits.
- No alerts are inferred when an entire crossing occurs between observations.
  Fragment recovery can fail for large fast displacement or crowds; ambiguous
  matches are rejected. A parallel pedestrian close to a bike can still be
  ambiguous despite geometry and motion constraints.
- FPS results cover short representative windows of these clips, not full-day
  production load. Backend/evidence IO remains synchronous. One slow inference
  can delay others until it returns, although priority rotates and capture does
  not queue old frames. Model loading also briefly blocks processing.
- Loaded model families stay cached until shutdown. Memory is bounded by model
  families, not camera count; no automatic family eviction or adaptive FPS.
- TensorRT and Linux were not exercised. CUDA and CPU smoke runs are reported
  below separately. Live Telegram/Socket.IO and production DB writes were not
  exercised. There were no backend/frontend code or schema changes requiring
  their build/test suites.

## Modified files

- `ai-cam/app/config.py`, `.env.example`, `README.md`: options and documentation.
- `ai-cam/app/core/{camera_config,camera_worker,capture,frame_buffer,model_registry,pose_tracking,stream_manager}.py`:
  policy routing, timestamps, scheduling, model lifecycle, isolation, metrics.
- `ai-cam/app/sources/opencv_source.py`: actual source FPS metadata.
- `ai-cam/app/tasks/intrusion/{task,state,association}.py`: rider/ROI/confirmation,
  short-gap continuity, uncertainty and scene false-positive checks.
- `ai-cam/app/tasks/license_plate/task.py`: only private tracking adapter and
  numpy output parsing; no OCR/TrOCR logic changes.
- `ai-cam/scripts/{benchmark_intrusion,benchmark_intrusion_runtime}.py`: offline
  replay, performance, optional labeled metrics and visual review artifacts.
- `ai-cam/scripts/evaluate_person_detector.py`: explicitly select bbox profile
  so this person-detector benchmark does not require pose-only settings.
- `ai-cam/tests/{test_pose_tracking,test_rider_intrusion,test_runtime_regressions,test_intrusion_evaluation}.py`:
  detection, positive/negative association, hidden legs, passengers, simultaneous
  bikes, fast entry, motion gate, short gaps/ID recovery,
  model selection, polling, fairness, capture reconnect, stale frames, evidence,
  camera disable, ANPR adapter and evaluator matching regressions.
- This report. Raw replay JSON, frame samples and smoke logs stay in gitignored
  `ai-cam/data/benchmarks/`; no CCTV frames are added to Git.

## Executed validation and measured results

Hardware: NVIDIA RTX 3050 Laptop GPU, 4096 MiB VRAM; Windows; Ultralytics 8.4.142; PyTorch 2.11.0+cu128; CUDA available. Native .pt weights with FP16; no TensorRT export.

Baseline suite: **101 passed in 8.75s**. Final suite command `.\.venv\Scripts\python.exe -m pytest tests -q`: **128 passed**. Python compileall completed successfully. Source/diff review and whitespace checking were performed on `dev` before committing.

Initial six-second daytime replay sweep, two camera inputs sharing the registry, paced inference without normal preview/backend/evidence IO. This sweep preceded the stationary-entry guard; it evaluates throughput, not final accuracy:

| Policy | Target per camera | Achieved per camera | Task p95 A/B (ms) | Missed deadlines A/B |
|---|---:|---|---|---|
| baseline | 5 | 5.00 / 5.00 | 29.64 / 34.09 | 0 / 0 |
| HIGH+rider | 5 | 5.00 / 5.00 | 29.20 / 27.94 | 0 / 0 |
| HIGH+rider | 8 | 8.00 / 8.00 | 29.28 / 32.79 | 0 / 0 |
| HIGH+rider | 10 | 10.00 / 10.00 | 26.43 / 22.06 | 0 / 0 |
| HIGH+rider | 12 | 12.00 / 12.00 | 27.45 / 26.59 | 0 / 0 |
| HIGH+rider | 15 | 15.00 / 15.00 | 30.72 / 27.50 | 3 / 22 |

The more realistic capture/scheduler/JPEG benchmark materially reduced throughput at a 10 FPS target. These 15-second runs excluded backend/recording IO; event handling was in-memory:

| Target per camera | Achieved A/B (FPS) |
|---:|---|
| 5 | 4.92 / 4.92 |
| 8 | 7.93 / 7.87 |
| 10 | 8.87 / 9.00 |

Select **8 FPS as an initial per-camera opt-in for two streams**, leaving the existing global 5 FPS default intact. The test does not establish 12–15 FPS with full preview and production event IO. Sparse deadline misses occurred even when average FPS reached target in the longer replays.

The 30-second motion-gated comparison used source seconds 2–32 in each daytime clip, with original task/state at 5 FPS and HIGH+rider at 8 FPS. This comparison is observational, without ground truth:

| Policy | Achieved A/B (FPS) | p95 A/B (ms) | Emitted track confirmations A/B | Rider pair observations A/B |
|---|---|---|---|---|
| baseline | 5.00 / 5.00 | 42.66 / 47.00 | 3 / 1 | 0 / 0 |
| HIGH+rider | 8.00 / 8.00 | 45.64 / 46.65 | 13 / 6 | 96 / 44 |

Rider pair observations are repeated frame-level associations, not unique riders. More confirmations do not establish better recall or fewer duplicates. Snapshot review verified visible riders and suppressed marker confirmations; a full-resolution crop verified a rider behind the bus, so vehicle overlap was not used as a human veto.

Night replay: two dark clips, source seconds 2–10. Original 5 FPS achieved 5.00/5.00; HIGH 10 FPS achieved 10.00/10.00. Both emitted zero confirmations. HIGH found three person observations in one clip, insufficient for confirmation. Night recall remains unproven.

CPU-only smoke replay ran on real frames for two source seconds with no pacing: approximately 16.18 FPS offline throughput. This confirms CPU execution and must not be read as measured live 5 FPS achievement.

ANPR smoke: `scripts/test_models.py --image data/benchmarks/license-smoke-frame.jpg` completed with vehicle/plate/TrOCR loaded on CUDA, five vehicles and one truck plate candidate. Cold first-frame processing took 2107.9ms; no stale-track finalization was expected after a single frame. The script also executed its existing synthetic OCR smoke, which is an execution check, not accuracy validation. `scripts/evaluate_person_detector.py --image ... --roi ...` completed on the same real frame with two persons and no first-frame intrusion. No Event/DB APIs were used by these diagnostic scripts.

Artifacts are in `ai-cam/data/benchmarks/`: daylight-two-camera.json (sweep), daylight-long-two-camera.json (pre-motion 30s run), daylight-motion-gate.json (motion gate comparison), night-two-camera.json, runtime-two-camera.json (capture/preview sweep), runtime-final.json (final runtime check), cpu-smoke.json, license-smoke.log, and reviewed snapshot folders. Intermediate replay files are retained as audit data; all remain gitignored.


Final runtime check (final motion-gated implementation; two streams, source offset 15s, 20s measured after 2s warmup; `runtime-final.json`):

| Camera | Achieved FPS | Task p50/p95 ms | Capture FPS | Final local frame age ms | Stale frames |
|---|---:|---|---:|---:|---:|
| 1 | 7.95 | 18.11 / 26.55 | 25.03 | 46.00 | 0 |
| 2 | 7.95 | 19.95 / 29.98 | 25.03 | 31.00 | 0 |

Final runtime PyTorch memory: 6.1 MiB allocated, 34.0 MiB reserved, 13.1 MiB peak allocated. This is tensor allocator usage for the intrusion process, not total device memory: CUDA context, desktop applications and other processes are excluded. In the baseline+new replay process, cached pose+detector used 12.4 MiB allocated / 40 MiB reserved / 19.5 MiB peak; baseline pose alone was 6.3 / 34 / 13.4 MiB. No OOM occurred. Mixed ANPR/TrOCR memory and steady-state throughput are not inferred from these intrusion-only runs.
