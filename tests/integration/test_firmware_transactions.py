"""Real coordinator/Agent processes; simulated flash only, never physical ports."""
from contextlib import closing
import json
import sqlite3

from test_network import lab as lab, wait_until


DEVICE = "lab-alpha:sim-esp32"
PATH = "/api/devices/" + DEVICE


def upload(client, version, **simulation):
    lease = client.post(PATH + "/control")
    assert lease.status_code == 200, lease.text
    data = b"VD-SIM\n" + json.dumps({"name": "Transactional firmware", "version": version, **simulation}).encode()
    response = client.post(PATH + "/firmware", files={"file": ("transaction.bin", data)},
                           data={"epoch": lease.json()["epoch"]})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def job(client, job_id):
    return next(j for j in client.get(PATH + "/firmware").json()["jobs"] if j["id"] == job_id)


def finished(client, job_id):
    return wait_until(lambda: (result if (result := job(client, job_id))["status"] in {"failed", "succeeded"} else None),
                      timeout=30, description="verified firmware terminal result")


def running_version(client):
    lease = client.post(PATH + "/control")
    assert lease.status_code == 200, lease.text
    before = client.get(PATH + "/logs").json()["latest_seq"]
    result = client.post(PATH + "/commands", json={"epoch": lease.json()["epoch"], "text": "status", "line_ending": "lf"})
    assert result.status_code == 200 and result.json()["ok"], result.text

    def reported():
        for record in client.get(PATH + "/logs", params={"after": before}).json()["records"]:
            try:
                value = json.loads(record["text"])
            except ValueError:
                continue
            if isinstance(value, dict) and "version" in value:
                return value["version"]
    return wait_until(reported, description="actual simulated firmware status response")


def test_readback_failure_restores_previous_firmware_and_reports_failure(lab):
    with lab.client() as client:
        baseline = finished(client, upload(client, "2.0.0"))
        assert baseline["status"] == "succeeded"
        assert baseline.get("integrity") == "verified", baseline
        assert running_version(client) == "2.0.0"

        rejected = finished(client, upload(client, "3.0.0", simulate_failure="verify"))
        assert rejected["status"] == "failed", rejected
        assert rejected["integrity"] == "failed"
        assert rejected["rollback_status"] == "succeeded"
        assert rejected["phase"] == "completed"
        assert len(rejected["backup_sha256"]) == 64
        assert running_version(client) == "2.0.0"
        with lab.client("viewer") as observer:
            assert job(observer, rejected["id"])["rollback_status"] == "succeeded"
        assert client.post(PATH + f'/firmware/{rejected["id"]}/rollback',
                           json={"confirm_hardware_idle": True}).status_code == 409


def test_network_loss_during_programming_finishes_locally_and_reconciles(lab):
    with lab.client() as client:
        job_id = upload(client, "network-verified", simulate_delay_ms=1000)
        wait_until(lambda: job(client, job_id).get("phase") == "writing", description="backup ready and write started")
        lab.server.terminate()
        lab.server.wait(8)

        def local_completion():
            with closing(sqlite3.connect(lab.directory / "lab-alpha" / "flash.sqlite3")) as database:
                row = database.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
                return row[0] if row and row[0] in {"succeeded", "failed"} else None
        assert wait_until(local_completion, timeout=30, description="Agent completion while coordinator is offline") == "succeeded"
        lab.start_server()
        with lab.client() as fresh:
            wait_until(lambda: lab.devices_ready(fresh), description="Agent reconciliation")
            restored = finished(fresh, job_id)
            assert restored["status"] == "succeeded"
            assert restored["integrity"] == "verified"
            assert restored["rollback_status"] == "ready"
            assert running_version(fresh) == "network-verified"


def test_agent_restart_preserves_backup_and_requires_explicit_restore(lab):
    with lab.client() as client:
        assert finished(client, upload(client, "2.0.0"))["status"] == "succeeded"
        job_id = upload(client, "interrupted-3.0", simulate_delay_ms=1000)
        before = wait_until(lambda: (current if (current := job(client, job_id)).get("phase") == "writing" else None),
                            description="durable backup before interruption")
        assert len(before["backup_sha256"]) == 64
        lab.agent_processes["lab-alpha"].kill()
        lab.agent_processes["lab-alpha"].wait(5)
        wait_until(lambda: job(client, job_id)["status"] == "unknown", description="lost Agent quarantined")
        lab.start_agent("lab-alpha")
        wait_until(lambda: any(a["id"] == "lab-alpha" and a["online"] for a in client.get("/api/agents").json()["agents"]),
                   description="restarted Agent ready for restore")
        current = job(client, job_id)
        assert current["status"] == "unknown"
        assert current["backup_sha256"] == before["backup_sha256"]
        assert client.post(PATH + "/control").status_code == 409
        endpoint = PATH + f"/firmware/{job_id}/rollback"
        assert client.post(PATH + f"/firmware/{job_id}/resolve", json={"confirm_hardware_idle": True}).status_code == 409
        assert client.post(endpoint, json={"confirm_hardware_idle": False}).status_code in {409, 422}
        with lab.client("viewer") as viewer:
            assert viewer.post(endpoint, json={"confirm_hardware_idle": True}).status_code == 403
        accepted = client.post(endpoint, json={"confirm_hardware_idle": True})
        assert accepted.status_code == 202, accepted.text
        result = finished(client, job_id)
        assert result["status"] == "failed"
        assert result["rollback_status"] == "succeeded"
        assert result["phase"] == "completed"
        assert running_version(client) == "2.0.0"


def test_failed_automatic_restore_remains_locked_until_retry(lab):
    with lab.client() as client:
        assert finished(client, upload(client, "2.0.0"))["status"] == "succeeded"
        job_id = upload(client, "bad-3.0", simulate_failure="rollback")
        failed = wait_until(lambda: (current if (current := job(client, job_id)).get("rollback_status") == "failed" else None),
                            description="failed automatic restore")
        assert failed["status"] == "unknown"
        assert failed["phase"] == "recovery_required"
        assert client.get(PATH).json()["status"] == "recovering"
        assert client.post(PATH + "/control").status_code == 409
        result = client.post(PATH + f"/firmware/{job_id}/rollback", json={"confirm_hardware_idle": True})
        assert result.status_code == 202, result.text
        assert finished(client, job_id)["rollback_status"] == "succeeded"
        assert running_version(client) == "2.0.0"


def test_replacement_state_cannot_discard_a_known_backup(lab):
    with lab.client() as client:
        assert finished(client, upload(client, "2.0.0"))["status"] == "succeeded"
        job_id = upload(client, "lost-state-3.0", simulate_delay_ms=1000)
        original = wait_until(lambda: (current if (current := job(client, job_id)).get("phase") == "writing" else None),
                              description="known durable backup before state loss")
        lab.agent_processes["lab-alpha"].kill()
        lab.agent_processes["lab-alpha"].wait(5)
        wait_until(lambda: job(client, job_id)["status"] == "unknown", description="interrupted job")
        # Preserve original files; replacement state models an unavailable disk/backup.
        lab.start_agent("lab-alpha", lab.directory / "replacement-firmware-state")
        wait_until(lambda: client.get(PATH).json()["online"], description="replacement Agent without backup")
        assert job(client, job_id)["backup_sha256"] == original["backup_sha256"]
        assert client.post(PATH + f"/firmware/{job_id}/resolve", json={"confirm_hardware_idle": True}).status_code == 409
        rejected = client.post(PATH + f"/firmware/{job_id}/rollback", json={"confirm_hardware_idle": True})
        assert rejected.status_code == 202, rejected.text
        assert job(client, job_id)["status"] == "unknown"
        assert job(client, job_id)["rollback_status"] == "ready"
        assert client.post(PATH + "/control").status_code == 409

        replacement = lab.agent_processes["lab-alpha"]
        replacement.terminate()
        replacement.wait(5)
        wait_until(lambda: not any(a["id"] == "lab-alpha" and a["online"]
                                  for a in client.get("/api/agents").json()["agents"]), description="replacement disconnected")
        lab.start_agent("lab-alpha")
        wait_until(lambda: any(a["id"] == "lab-alpha" and a["online"]
                              for a in client.get("/api/agents").json()["agents"]), description="original state recovered")
        accepted = client.post(PATH + f"/firmware/{job_id}/rollback", json={"confirm_hardware_idle": True})
        assert accepted.status_code == 202, accepted.text
        assert finished(client, job_id)["rollback_status"] == "succeeded"
        assert running_version(client) == "2.0.0"
