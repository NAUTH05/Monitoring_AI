from scripts.benchmark_intrusion import event_metrics


def test_metrics_match_once_and_keep_cameras_and_categories_separate():
    labels = [{"camera": "a", "start_s": 1, "end_s": 2, "category": "rider"},
              {"camera": "b", "start_s": 1, "end_s": 2, "category": "fast_crossing"}]
    events = [{"camera": "a", "time_s": 1.2}, {"camera": "a", "time_s": 1.4}]
    result = event_metrics(events, labels, 60)
    assert (result["tp"], result["fp"], result["fn"]) == (1,1,1)
    assert result["duplicate_events"] == 1 and result["precision"] == .5
    assert result["categories"]["rider"]["recall"] == 1
    assert result["categories"]["fast_crossing"]["recall"] == 0
    assert result["false_alerts_per_hour"] == 60
