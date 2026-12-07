"""The load experiment must measure sent/delivered traffic, never invent capacity."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]


def test_isolated_benchmark_restarts_between_profiles_and_measures_two_observers(tmp_path):
    output = tmp_path / "load.json"
    result = subprocess.run([sys.executable, str(ROOT / "scripts/benchmark.py"),
                             "--rates", "30,60", "--seconds", "1", "--viewers", "2",
                             "--payload-bytes", "64", "--output", str(output)],
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr + result.stdout
    report = json.loads(output.read_text())
    assert report["simulated"] is True
    assert [profile["target_records_per_second"] for profile in report["profiles"]] == [30, 60]
    for profile, expected_records in zip(report["profiles"], (30, 60)):
        assert profile["sent_records"] == expected_records
        assert profile["sent_payload_bytes"] == expected_records * 64
        assert len(profile["observers"]) == 2
        assert all(o["unique_records"] == expected_records and o["missing_records"] == 0 for o in profile["observers"])
        assert all(o["duplicate_records"] == 0 for o in profile["observers"])
        assert profile["all_records_delivered"] is True
        assert profile["achieved_send_rate"] > 0
    assert report["maximum_capacity_established"] is False


def test_benchmark_reports_loss_and_duplicates_without_overclaiming():
    path = ROOT / "scripts/benchmark.py"
    assert path.exists(), "Reproducible capacity experiment is missing"
    spec = importlib.util.spec_from_file_location("vd_benchmark", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.observer_result([1, 1, 3, 4], expected=5, ages=[5, 10, 20], elapsed=1)
    assert report["unique_records"] == 3
    assert report["missing_records"] == 2
    assert report["duplicate_records"] == 1
