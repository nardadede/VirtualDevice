import importlib.util
from pathlib import Path

import pytest


def metrics_type():
    path = Path(__file__).resolve().parents[2] / "scripts" / "measure.py"
    assert path.is_file(), "Measurement tool is not implemented"
    spec = importlib.util.spec_from_file_location("measurement", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Metrics


def test_measurements_deduplicate_replay_and_separate_clock_skew():
    metrics = metrics_type()()
    base = {"stream_id": "one", "device_id": "a:b", "timestamp": "2026-10-11T00:00:00+00:00", "text": "hello"}
    metrics.record({**base, "seq": 1}, received_at=1791676800.1)
    metrics.record({**base, "seq": 1}, received_at=1791676800.2, replay=True)
    metrics.record({**base, "seq": 2}, received_at=1791676800.3, replay=True)
    metrics.record({**base, "seq": 4}, received_at=1791676799.0)
    result = metrics.summary(elapsed=2)
    assert result["unique_records"] == 3
    assert result["duplicates"] == 1
    assert result["recovered_records"] == 1
    assert result["missing_sequences"] == 1
    assert result["clock_skew_samples"] == 1
    assert result["records_per_second"] == 1.5
    assert result["payload_bytes_per_second"] == 7.5
    assert result["arrival_age_ms"]["p50"] == pytest.approx(200, abs=1)


def test_stream_reset_is_not_counted_as_negative_gap():
    metrics = metrics_type()()
    metrics.record({"stream_id": "one", "seq": 45, "text": "a"}, received_at=100)
    metrics.record({"stream_id": "two", "seq": 1, "text": "b"}, received_at=101)
    result = metrics.summary(elapsed=1)
    assert result["stream_resets"] == 1
    assert result["missing_sequences"] == 0
    assert result["arrival_age_ms"]["p95"] is None


def test_agent_and_browser_recovery_provenance_deduplicate_independently():
    metrics = metrics_type()()
    base = {"stream_id": "one", "device_id": "a:b", "text": "sample"}
    metrics.record({**base, "seq": 1}, received_at=100, agent_replay=True)
    metrics.record({**base, "seq": 1}, received_at=101, replay=True)
    metrics.record({**base, "seq": 2}, received_at=102, replay=True)
    metrics.record({**base, "seq": 3}, received_at=103)
    result = metrics.summary(4)
    assert result["agent_replayed_records"] == 1
    assert result["browser_recovered_records"] == 1
    assert result["recovered_records"] == 2
    assert result["duplicates"] == 1


def test_device_availability_gap_ignores_repeated_inventory_and_initial_online():
    metrics = metrics_type()()
    metrics.device_status(True, received_at=100, monotonic_at=1)
    metrics.device_status(False, received_at=101, monotonic_at=2)
    metrics.device_status(False, received_at=102, monotonic_at=3)
    metrics.device_status(True, received_at=110, monotonic_at=11)
    metrics.device_status(True, received_at=111, monotonic_at=12)
    result = metrics.summary(12)
    assert len(result["device_unavailable_intervals"]) == 1
    assert result["device_unavailable_intervals"][0]["unavailable_ms"] == 9000
    assert result["device_currently_unavailable"] is False
