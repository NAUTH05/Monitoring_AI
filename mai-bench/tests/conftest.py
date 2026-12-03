"""A missing repository or skipped essential test is a failure, never a pass."""
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mai_bench.provenance import repo_root,source_hashes,benchmark_hashes

_reports=[]
ESSENTIAL={'test_full_task_equivalence_profiles_and_variable_intervals',
           'test_legacy_requires_actual_visible_keypoints_and_boundary_inclusion',
           'test_fast_rider_hidden_legs_and_vehicle_only_negative',
           'test_occlusion_fragmentation_frame_drops_missing_tracks_multiple_cameras',
           'test_short_entries_intermittent_and_low_reliability_do_not_confirm',
           'test_static_motion_gate_nonconvex_roi_and_no_person_checkpoint',
           'test_timestamp_reversal_fails_and_single_class_falls_back',
           'test_match_unique_ground_truth_duplicates_and_zero_f1',
           'test_hook_is_bounded_multicamera_flushes_and_preserves_result',
           'test_synthetic_pipeline_determinism_and_manuscript_mapping',
           'test_split_leakage_missing_annotations_and_baseline_provenance',
           'test_cache_drift_is_rejected','test_kappa_includes_jointly_reviewed_negative_only_videos',
           'test_readonly_collector_empty_cohort_preserves_evidence_schema',
           'test_observed_cadence_records_stale_drop_and_capture_clock'}


def pytest_runtest_logreport(report):
    _reports.append(report)


def pytest_sessionfinish(session,exitstatus):
    skipped=sum(r.skipped for r in _reports)
    failed=sum(r.failed for r in _reports)
    covered={r.nodeid.split('::')[-1].split('[')[0] for r in _reports if r.passed and r.when=='call'}
    missing=sorted(ESSENTIAL-covered)
    passed_nodes={r.nodeid.split('::')[-1] for r in _reports if r.passed and r.when=='call'}
    missing += [f'profile:{profile}' for profile in ('LEGACY','NORMAL','CUSTOM','HIGH')
                if f'test_full_task_equivalence_profiles_and_variable_intervals[{profile}]' not in passed_nodes]
    if skipped or missing:session.exitstatus=1
    receipt={"status":"PASS" if exitstatus==0 and not skipped and not missing else "FAIL","skipped":skipped,"failed":failed,'missing_essential_tests':missing,
             "passed":sum(r.passed and r.when=="call" for r in _reports),"source_hashes":source_hashes(repo_root()),
             "benchmark_hashes":benchmark_hashes()}
    path=Path(__file__).resolve().parents[1]/"compatibility.json"
    path.write_text(json.dumps(receipt,indent=2),encoding="utf-8")
