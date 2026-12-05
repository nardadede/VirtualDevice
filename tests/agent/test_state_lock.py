import subprocess
import sys

import pytest

from virtualdevice.agent.journal import FlashJournal


def test_second_process_cannot_mutate_live_journal_and_lock_releases_on_close(tmp_path):
    first = FlashJournal(tmp_path, "lab")
    first.put("live", "lab:sim-esp32", "running", 35, "Programming")
    script = "from virtualdevice.agent.journal import FlashJournal; import sys; j=FlashJournal(sys.argv[1],'lab');j.close()"
    try:
        duplicate = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=5)
        assert duplicate.returncode != 0 and "already in use" in duplicate.stderr
        assert first.jobs["live"]["status"] == "running"
    finally:
        first.close()
    replacement = subprocess.run([sys.executable, "-c", script, str(tmp_path)], capture_output=True, text=True, timeout=5)
    assert replacement.returncode == 0, replacement.stderr


def test_kernel_releases_state_lock_after_parent_is_killed(tmp_path):
    script = "from virtualdevice.agent.journal import FlashJournal; import sys,time; j=FlashJournal(sys.argv[1],'lab');j.put('live','lab:sim-esp32','running',35,'Programming');print('ready',flush=True);time.sleep(30)"
    parent = subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert parent.stdout.readline().strip() == "ready"
        with pytest.raises(ValueError, match="already in use"):
            FlashJournal(tmp_path, "lab")
    finally:
        parent.kill()
        parent.communicate(timeout=5)
    replacement = FlashJournal(tmp_path, "lab")
    assert replacement.jobs["live"]["status"] == "unknown"
    replacement.close()
