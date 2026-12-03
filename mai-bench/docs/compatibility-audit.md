# MAI-BENCH compatibility audit — 3 December 2026

MAI-BENCH 0.2.0 now evaluates the actual checked-out `IntrusionTask`, including pose contact, bbox contact, rider association, motion checks, temporal gaps and identity continuity. The copied C0–C5 rules remain explicitly historical experiments for manuscript 4b. The software validation passed; the available footage does not establish scientific accuracy, live delivery reliability or manuscript readiness.

## Source and experiment provenance

The checkout was clean before this audit. `origin/dev` was fetched and inspected; both the local checkout and remote dev resolve to **ade038b8da08120b9fc82232a5dec7114429bab8**. A final `git ls-remote origin refs/heads/dev` confirmed that target. No substitution of main occurred. Current changes are an uncommitted working-tree revision on that base; per-file hashes distinguish them from the original commit. The last committed benchmark revision is recorded separately in every manifest.

The supplied source folder was compared with the pre-audit Git files: 22 of 23 comparable files matched after line-ending normalization; only README differed. The before/after document hashes, checkpoint hashes, dataset hashes, tracker YAML, configurations and dependency versions are recorded in `audit-provenance.json`. This document uses repository-relative source locators so it remains usable after moving the checkout.

| Observed component | Value |
|---|---|
| OS / Python | Windows, Python 3.12.10 |
| PyTorch / CUDA | 2.11.0+cu128 / CUDA 12.8; physically available |
| GPU | NVIDIA GeForce RTX 3050 Laptop GPU, 4 GB |
| Ultralytics / OpenCV | 8.4.142 / 5.0.0.93 |
| NumPy / pandas / SciPy | 2.5.3 / 2.2.3 / 1.17.1 |
| Tracking | Actual runtime `PoseTrackingSession` and Ultralytics ByteTrack; YAML parameters and hash in manifests |
| Person checkpoint SHA-256 | f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36 |
| Pose checkpoint SHA-256 | c6fa93dd1ee4a2c18c900a45c1d864a1c6f7aba75d84f91648a30b7fb641d212 |

The final manifest expansion exposed and fixed a Windows Path serialization regression before the final successful suite; failed intermediate runs were not treated as compatibility receipts.

The environment setup encountered unavailable packages on the default package index and a public-index read timeout. The benchmark ran in a separate `.venv` using existing AI-Cam, user scientific and bundled document libraries through explicit `.pth` paths. The inference environment was not upgraded. `requirements.audit.txt` records the versions actually imported; `requirements.txt` describes a normal fresh install. Fresh installation on an unrestricted package index was not independently completed.

A read-only database export found four non-deleted intrusion-enabled camera/module configurations, two active. Their saved intrusion JSON contained ROI polygons and no sensitivity-profile override; the inspected local environment specified 5 FPS, confidence .35, overlap .15, N=3, dwell 1000 ms, cooldown 5000 ms, exit=5 and lost=30, with LEGACY fallback and rider mode off. The authorized MP4s are not verified mappings to these camera records. Therefore their experimental policies are `DEV_DECLARED`, never `C2_default`.

The AI-Cam status and backend HTTP services were not reachable during the audit. Saved configuration does not prove a running service's actual cadence or settings. The database export, its hash and the baseline environment snapshot are retained under `ai-cam/data/mai-bench-audit/`; credentials and source URLs were omitted from tracked reports.

## Compatibility matrix

| Benchmark component | Current MonitoringAI evidence | Original mismatch and metric impact | Implemented resolution / status | Verification |
|---|---|---|---|---|
| Repo discovery and compatibility | `ai-cam/app/tasks/intrusion/state.py:148` | Default `/repo` caused 33 skips; supplying the real checkout exposed 31 copied-FSM failures. A green exit could falsely imply equivalence. | Repository and expected SHA required. A complete receipt binds runtime, benchmark and test hashes; missing essential scenarios, failures or skips fail validation. **PASS** | Before: 1 pass/33 skips, then 31 failures/3 passes. After: 61 passes, zero skips; `check` PASS. |
| LEGACY replay | `ai-cam/app/tasks/intrusion/task.py:118`; `geometry.py:120`; `model_registry.py:75` | Bbox-only cache lacked pose joints and confidence; could count body overlap without valid knee/ankle contact. | Replay loads native pose session and preserves all keypoints. Actual task applies spatial policy. **PASS** | Profile equivalence; invisible/invalid joints, boundary, missing pose; 120 real pose observations. |
| NORMAL / CUSTOM | `state.py:83`; `geometry.py:187` | One fixed bbox/FSM approximation ignored per-camera overrides and current confirmation logic. | `production.py:98` loads the actual task/config; no copied deployed FSM. **PASS** | Exact full-result comparison across both profiles, variable intervals and boundary cases. |
| HIGH confirmation | `state.py:175`; `state.py:201`; `task.py:197` | Old dwell/debounce ignored reliable observations, fast entry, motion and gap resets, biasing latency and short-event recall. | Native `IntrusionTask` and `IntrusionTracker` execute all checks. **PASS** | Static-motion negative; fast/short/low-confidence traces; intermittent detections and gaps. |
| Rider association | `association.py:78`; `task.py:200`; `model_registry.py:195` | Person-only tracking cache discarded vehicle classes; fabricated class IDs could create unsupported rider capability. | Metadata-derived person/motorcycle/bicycle classes, separate native class trackers, actual association. Single-class fallback stays person-only. **PASS** | Fast moving rider with hidden legs, vehicle-only negative, wrong-motion negative in existing AI tests, checkpoint-without-person rejection. |
| Identity continuity / lifecycle | `association.py:48`; `state.py:148`; `task.py:197` | ID switches and missed detections could be mistaken for new physical intrusions; old tracker had different reset/prune semantics. | Native continuity, cooldown, exit/rearm and pruning; historical variants isolated. **PASS** | Randomized state traces; occlusion/fragmentation/missing tracks; existing rearm/cooldown tests; two independent camera adapters. |
| Per-camera scheduling and timestamps | `camera_worker.py:133`; `stream_manager.py:122`; `frame_buffer.py:41`; `camera_config.py:65` | Offline k/f and wall-clock throughput were conflated; live scheduler skips/staleness unrepresented. | Named `fixed_cadence_offline` and mapped `observed_cadence` modes. Capture, PTS, observed processing and FSM clocks separate. Stale samples do not tick the task. **PASS, with field alignment requirement** | Observed-cadence regression validates dropped sequence 1→3→6 and a stale sample; independent wall/monotonic clocks retained. |
| Replay provenance | `model_registry.py:167`; `config.py:190` | Cached boxes could silently survive code/model/ROI changes and be relabeled current. | Cache fingerprints bind code, adapter, video, ROI, mapped input, policy and actual selected checkpoint, including engine files. **PASS** | Cache-drift regression, new real-v4 caches, exact native decision replay. |
| Optional live hook | `camera_worker.py:154`; `pose_tracking.py:5`; new `core/benchmark.py:5` | Old patch targeted outdated signatures; no explicit enable flag, bounded logging or accurate task clocks. | Disabled by default; bounded per-worker queue, unique files, health/drop counters, raw inputs/results, capture and processing clocks, annotation/JPEG timings and event-ID mappings. **PASS for tested workloads** | Six closed enabled camera sessions, zero lost/error records; 484 recorded native frames replay identically. |
| Backend event/evidence contract | `backend/prisma/schema.prisma:124` and `:150`; `camera_worker.py:216` | Event persistence, metadata and readable evidence were conflated; inner joins could hide failures. | Separate events, deliveries and evidence exports, including events without evidence; optional byte/decode checks. **PASS for schema and local adapter** | Actual bounded read-only PostgreSQL collection; empty-cohort regression; runtime event-attribution tests. |
| Telegram media outcomes | `schema.prisma:412`; `telegram.dispatcher.ts:188`, `:202`; `telegram.store.ts:236`; `telegram.types.ts:65` | SENT without regex fallback was wrongly treated as photo success. A successful text fallback has PHOTO_FAILED. | Read persistent `media_outcome`. Denominator is one stored event/bot/recipient delivery row; photo denominator explicitly includes PHOTO_SENT/FAILED/PENDING. **PASS for logic, field rate NOT MEASURED** | Multiple-recipient/outcome tests; real collection had zero cohort events and therefore no delivery estimate. |
| Evidence storage safety | `telegram.evidence.ts:34` and `:134` | Unrestricted database media URL fetch could allow SSRF or unsafe paths; missing bytes could masquerade as evidence success. | `evidence.py` resolves trusted local roots or configured MinIO keys; canonicalization, owner checks, traversal/symlink rejection, bounded bytes/dimensions; no DB-controlled host requests. **PASS for unit/local checks** | Six attack-reference cases plus existence/readability/decodability/ownership separation. Live MinIO service not exercised. |
| Event matching / statistics | `mai_bench/metrics.py:14`, `:67`, `:82` | Time-only lookup could associate latency with the wrong overlapping GT event; DUP, undefined F1, bootstrap negative sessions and McNemar corrections were wrong or ambiguous. | One-to-one maximum-cardinality matching with exact IDs, distinct TP/FN/FA/DUP, paper/strict precision, both duplicate denominators, seeded cluster bootstrap and Wilson/Holm/McNemar. **PASS** | Known-count fixtures, duplicate validation, zero-detection F1, reproducible report outputs. |
| Annotation agreement / splits | `mai_bench/label.py:133`; `check.py:12`; `report.py:43` | Kappa used only positive-video intersection and invented five seconds of negatives. Tuning could mix final-test data. | Explicit common review coverage includes negative-only clips; independent files and midpoint convention. Session/content split checks, complete-annotation gate, val-only frozen tuning. **PASS** | Shared negative-cohort fixture; leakage/incomplete-GT rejection; tune/report determinism. |
| Manuscript mapping | Supplied manuscript 4a tables and figures; `report.py:93` | Export filenames targeted an older manuscript, risking wrong table placement and demo leakage. | Tables 3–8/Figures 2–3 evidence map, per-cell method/run/hash provenance, missing-evidence checklist; synthetic watermark. **PASS** | Synthetic pipeline output assertions and real UNLABELLED reports; original DOCX checksums unchanged. |

`mai_bench/fsm.py` intentionally remains an experimental historical implementation. Its C2 is not silently presented as current dev. `--repo` no longer upgrades the historical variant; the deployed task is separately evaluated. `C2_default` additionally requires a source-mapped, SHA-bound camera export for every video.

## Executed verification and observations

| Check | Result and scope |
|---|---|
| `mai-bench/.venv/Scripts/python.exe -m pytest tests -q` in mai-bench | **61 passed, zero skipped**. Tests cover all four profiles; missing essential profile/scenario coverage invalidates the receipt. |
| `ai-cam/.venv/Scripts/python.exe -m pytest tests -q` in ai-cam | **128 passed**. Existing detection, tracking, scheduling, cooldown, evidence-attribution and recovery regressions remain valid. |
| `python -m mai_bench check -c config.yaml` | **PASS**, four UNLABELLED videos, zero GT labels, declared baseline. |
| Synthetic `make_demo` → check → rules → tune → report | **PASS**, visibly SYNTHETIC / NOT FOR PUBLICATION; held-out test path, deterministic rule decisions, selection and numerical reports. Placeholder videos never support hardware or neural-network claims. |
| Real replay → rules → report, LEGACY | Four clips × first six seconds, 5 FPS, 120 task observations. Exact native replay-result equality. Two emitted diagnostic alerts; accuracy/recall/FA/latency **NOT MEASURED**. |
| Real replay → rules → report, HIGH + rider | Same four six-second spans, 8 FPS, 192 task observations. Exact native replay-result equality. Seven emitted diagnostic alerts; accuracy/recall/FA/latency **NOT MEASURED**. |
| Actual PostgreSQL collector | Explicit two-camera, five-minute cohort; read-only transactions; zero events. No historical image/object opened. Schema queries passed; rates are **NOT MEASURED**. |
| Instrumentation rollback patch | `git apply --reverse --check mai-bench/patches/camera_worker.patch` from repo root **PASS**; no reverse patch was actually applied. |
| Word operating guide | Final rev3 rendered through installed Word to PDF, all four pages visually inspected. Original tutorial and manuscripts unchanged by SHA-256. |

The four authorized sources are under `C:/New_System_Content_Folder/Videos/MonitoringAI`, including the nested download folder. Source metadata is approximately 25 FPS (one file 25.000662 FPS), at 2688×1520 or 2560×1440. Each full clip is about five minutes; only the first six seconds per file were used in these exploratory replay checks. The fixed experimental ROI was `[[.25,.3],[.8,.3],[.8,.95],[.25,.95]]`, not a verified field ROI. Native alert counts are diagnostics, not TP or FA. Comparing LEGACY with HIGH here also changes detector, policy and sampling rate; those counts are not an isolated ablation or accuracy comparison.

The final real reports are in `ai-cam/data/mai-bench-audit/exploratory-v4/runs/{legacy,high}/report/`. They explicitly retain NOT MEASURED for scientific results and INCOMPLETE / NOT SUBMISSION READY. The synthetic report is separate at `mai-bench/demo/final-v4/runs/demo/report/`.

### Physical hook overhead trials

Three paired trials used two paced local video sources, native shared-model inference, per-camera tracking and JPEG previews. Each trial had a two-second warmup and ten-second measurement window at an 8 FPS target. Order alternated off/on, on/off, off/on. Events were counted in memory; backend calls and evidence recording were excluded. This is a physical workload on the recorded GPU, not simulation.

| Pair | Hook off: FPS camera 0 / 1 | Hook on: FPS camera 0 / 1 | Hook off: task p95 ms 0 / 1 | Hook on: task p95 ms 0 / 1 |
|---|---|---|---|---|
| 1 | 7.80 / 7.70 | 8.00 / 8.00 | 49.95 / 45.90 | 24.67 / 24.33 |
| 2 | 7.988 / 7.988 | 8.00 / 8.00 | 32.02 / 31.15 | 32.92 / 33.87 |
| 3 | 7.988 / 7.988 | 7.988 / 7.988 | 33.17 / 33.99 | 31.78 / 33.23 |

These short capped runs show run-to-run variation and do not establish a zero-overhead claim or a performance improvement from logging. Enabled-session logs had zero dropped records/write errors. `scripts/verify_hook_replay.py` recomputed all task outputs, including derived diagnostics and event decisions, for **484 frames in six camera sessions**, with exact equality. Recorded upstream YOLO timing/detection diagnostics were carried through; their inference times were not re-estimated from cached boxes. Raw logs, trial JSON, hashes and verification metadata are retained in `ai-cam/data/mai-bench-audit/hook-overhead-final*` and `hook-replay-equivalence-final.json`.

No five-replicate ten-minute scalability experiment was performed. Table 8 therefore stays NOT MEASURED. Resource summaries are whole-host CPU and GPU-0 scope when monitored; they must be collected on the same bounded trial interval.

## Manuscript 4b applicability

The original theoretical model is preserved, including K=max(N,ceil(Td*f)+1). Its consequences require its declared model, not merely similarly named thresholds.

| Hypothesis | Required assumptions | Applicability to current dev and required evidence |
|---|---|---|
| H1 rule-confirmation delay | Uninterrupted observations at fixed cadence, stable identity, original N-and-dwell rule | Conditional for a matching basic policy. HIGH fast confirmation/motion checks alter the stopping rule. Never claim the old bound for HIGH without a new derivation. No field test measured. |
| H2 Markov false alarms / C2–C3 reset | Independently estimated two-state negative-observation process, fixed K and cadence; original historical C2 versus reset C3 | Historical comparison only. Dev already resets entering dwell and adds temporal/motion policies. Need complete negative footage, estimated a/b with uncertainty and dependence diagnostics; no confirmation measured. |
| H3 identity fragmentation / duplicates | Independent identity-switch process and no short-gap recovery | Current dev performs bounded continuity recovery; old linear duplicate approximation does not directly apply. Requires physical-person identity GT and recovery-aware analysis. |
| H4 overlap versus foot/hybrid | Common detector, same tracked observations and independently labeled physical ROI events/strata | Historical C2/C4/C5 only on the same cache. LEGACY knees/ankles and rider footprints are distinct policies; do not equate them to bbox bottom-center. No stratified validation measured. |
| H5 cadence loss | Measured effective cadence and a specified missing-frame process, with burst/dependence assumptions checked | Replay actual mapped cadence where available; scheduler/stale drops are not automatically IID Bernoulli. No field hypothesis test measured. |

Potential new empirical questions are whether reliable fast-entry improves short-rider recall at a fixed false-alert ceiling, whether continuity recovery lowers duplicates with known identity switches, and whether the motion gate suppresses static false candidates while preserving genuine entries. These are proposed experiments, not validated claims or changes to manuscript 4b's mathematics.

## Manuscript 4a integration and missing evidence

| Location | Export | Current evidential status |
|---|---|---|
| Table 3 | `table3_dataset.csv` | Source dimensions/FPS, experimental policy, evaluated spans and split identifiers observed; field dataset/GT incomplete. |
| Table 4 | `table4_event_results.csv` | TP/FN/FA/DUP, precision/strict precision/recall/F1, intervals, FA/hour and duplicates per intrusion: NOT MEASURED on real data. |
| Table 5 | `table5_stratified.csv` | Clear/occluded/negative strata: NOT MEASURED. |
| Table 6 | `table6_hypotheses.csv` | Assumptions/applicability documented; independent H1–H5 tests NOT MEASURED. |
| Table 7 | `table7_operational.csv` | Live GT-confirmation/core/Telegram/E2E and recipient photo rates NOT MEASURED. A zero-event export is not 100% delivery. |
| Table 8 | `table8_scalability.csv` | Required replication and trial duration absent: NOT MEASURED. Short hook trials remain separate. |
| Figure 2 | `fig2_validation_pr.png` | Synthetic plumbing demonstrated; real validation PR NOT MEASURED. |
| Figure 3 | Candidate image plus human review | No field figure generated/published; human privacy review remains required. |

`evidence-map.json` links cells/artifacts to dataset hashes, run ID, commit, manifest ID and calculation method. It does not automatically authorize manuscript insertion. `missing-evidence-checklist.md` contains the remaining data-collection tasks. Original 4a/4b placeholders and academic formatting were preserved because validated publication results are unavailable; no submission-ready manuscript copy was manufactured.

Core system latency and rule confirmation are different clocks/events. Telegram latency ends at recorded API acknowledgement, not human reading. Actual E2E additionally needs an independently calibrated physical GT timeline; decoded-frame arrival plus NTP offsets alone cannot measure sensor/network/decode delay. Async delivery percentiles must never be added to offline inference percentiles and advertised as measured E2E.

## Modified files and operation

The audit manifest preserves the pre-commit measurement snapshot and its source hashes. Publishing this work does not relabel those measurements with a later commit. New synthetic demos pin the actual checkout SHA, so their compatibility validation continues to work after the audit is committed. Field configurations must deliberately select their evaluated commit; the example retains the original audit target.

Production edits are confined to `ai-cam/app/core/camera_worker.py`, `frame_buffer.py`, `pose_tracking.py` and new `benchmark.py`, plus the regenerated version-specific patch. They retain optional metadata/results for logging; intrusion task/state/geometry/association/config/model decisions were not changed.

Benchmark changes cover native production/replay adapters; runtime/test/input provenance; validation; historical-rule separation; bounded hooks; read-only collection and storage safety; matching/statistics; coverage-based agreement; recorder/monitor/snapshot outputs; manuscript exporters; CLI/configuration/dependencies; documentation and regressions. Supporting scripts build the guide, execute paired native trials and verify closed native logs.

Use the README's PowerShell or Linux workflow. Mandatory startup commands from `mai-bench` are `python -m pytest tests -q` and `python -m mai_bench check -c config.yaml`. Change the expected commit deliberately when deploying another dev revision and repeat equivalence validation. Use a new run directory for changed inputs or policies; never retrofit current provenance onto old inference caches.

The hook is enabled only with `MAI_BENCH_ENABLED=true`, `MAI_BENCH_LOG_DIR`, `MAI_BENCH_MANIFEST` and an importable toolkit path. Its manifest must match the active runtime sources. No persistent service was started or reconfigured in this audit. To disable, unset these variables and restart normally. For source removal on this exact version, run `git -C .. apply --reverse --check mai-bench/patches/camera_worker.patch` from mai-bench; inspect before removing `--check`. No database/model rollback is needed.

No production database writes, migrations, notification sends, checkpoint changes or original-document overwrites occurred. Real MinIO integration, external camera timing, Telegram delivery and the complete field experiment remain unverified. The repaired pipeline exposes those omissions rather than replacing them with demo numbers.
