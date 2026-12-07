"""Configuration invariants for the local demo supervisor."""

import importlib.util
import json
from pathlib import Path


def load_launcher():
    path = Path(__file__).resolve().parents[2] / "scripts" / "demo.py"
    assert path.is_file(), "The runnable local demo supervisor has not been implemented"
    spec = importlib.util.spec_from_file_location("demo_launcher", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_credentials_persist_and_each_agent_has_own_secret(tmp_path):
    launcher = load_launcher()
    first = launcher.load_config(tmp_path)
    second = launcher.load_config(tmp_path)
    assert first == second
    keys = first["agent_keys"]
    assert set(keys) == {"lab-alpha", "lab-beta"}
    assert len(set(keys.values())) == 2
    assert all(len(key) >= 40 for key in keys.values())
    assert len(first["admin_password"]) >= 32


def test_demo_environment_is_local_and_does_not_mutate_parent(tmp_path, monkeypatch):
    launcher = load_launcher()
    monkeypatch.setenv("VD_DEMO", "false")
    import os
    env = launcher.server_environment(tmp_path, 8765)
    assert os.environ["VD_DEMO"] == "false"
    assert env["VD_DEMO"] == "true"
    assert env["VD_ALLOWED_ORIGINS"] == "http://127.0.0.1:8765,http://localhost:8765"
    assert len(json.loads(env["VD_AGENT_KEYS"])) == 2
    assert Path(env["VD_DATABASE"]).parent == tmp_path
