"""Authorization, durable evidence and receipt races for firmware restoration."""

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from test_server import acknowledged_request, descriptor, hello, login, make_app
from virtualdevice.server.coordinator import Agent, Browser, Coordinator


BACKUP_HASH = "b" * 64
ROLLBACK_URL = "/api/devices/lab:esp/firmware/uncertain-job/rollback"
ATTESTATION = {"confirm_hardware_idle": True}


def unknown_job(**changes):
    return dict(
        id="uncertain-job", device_id="lab:esp", filename="image.bin", size=5,
        sha256="a" * 64, status="unknown", progress=40, message="Interrupted write",
        created_at="2026-10-19T00:00:00Z", updated_at="2026-10-19T00:00:00Z", simulated=True,
        phase="recovery_required", integrity="pending", rollback_status="ready", backup_sha256=BACKUP_HASH,
    ) | changes


def report(**changes):
    return dict(
        job_id="uncertain-job", device_id="lab:esp", status="unknown", progress=40,
        message="Interrupted write", phase="recovery_required", integrity="pending",
        rollback_status="ready", backup_sha256=BACKUP_HASH,
    ) | changes


@pytest.fixture
async def rig(tmp_path):
    app = make_app(tmp_path, ack_timeout=0.03)
    async with app.router.lifespan_context(app):
        coord = app.state.coordinator

        class Socket:
            def __init__(self):
                self.frames = []
                self.reply = True
                self.before_ack = None

            async def send_json(self, frame):
                self.frames.append(frame)
                if "command_id" not in frame:
                    return
                if self.before_ack:
                    self.before_ack()
                if self.reply is not None:
                    coord.ack(agent, dict(command_id=frame["command_id"], ok=self.reply, message="Agent receipt"))

            async def close(self, code):
                pass

        socket = Socket()
        agent = Agent("lab", "Lab", True, socket)
        await coord.attach(agent, [{**descriptor(), "online": False}], [])
        socket.frames.clear()
        job = unknown_job()
        coord.jobs[job["id"]] = job
        coord.flash_locks["lab:esp"] = job["id"]
        app.state.store.save_job(job)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            result = await client.post("/api/auth/demo", json={"role": "operator"})
            assert result.status_code == 200
            yield SimpleNamespace(
                app=app, coord=coord, store=app.state.store, client=client, socket=socket,
                agent=agent, job=job, token=client.cookies.get("vd_session"), user=result.json()["user"],
            )


@pytest.mark.parametrize("bad", [
    {"phase": "boot_healthy"}, {"phase": None}, {"integrity": "probably"},
    {"rollback_status": "available"}, {"backup_sha256": "B" * 64}, {"backup_sha256": "abc"},
    {"status": "succeeded", "integrity": "pending"},
    {"status": "succeeded", "integrity": "verified", "rollback_status": "succeeded"},
    {"status": "failed", "rollback_status": "running"},
    {"status": "failed", "rollback_status": "failed"},
])
async def test_invalid_rollback_metadata_does_not_modify_or_unlock_job(rig, bad):
    previous = dict(rig.job)
    with pytest.raises(ValueError):
        rig.coord.job_report("lab", report(**bad))
    assert rig.job == previous
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


async def test_metadata_persists_broadcasts_and_survives_restart(rig):
    browser = Browser(rig.socket, rig.token, asyncio.Queue(maxsize=20))
    rig.coord.browsers.add(browser)
    rig.coord.job_report("lab", report(
        status="running", phase="verifying", integrity="failed", rollback_status="running",
    ))
    event = browser.queue.get_nowait()
    assert event["type"] == "firmware"
    assert event["job"]["phase"] == "verifying"
    assert event["job"]["integrity"] == "failed"
    persisted = rig.store.jobs("lab:esp")[0]
    assert persisted["rollback_status"] == "running"
    assert persisted["backup_sha256"] == BACKUP_HASH
    restarted = Coordinator(rig.app.state.settings, rig.store)
    recovered = restarted.jobs["uncertain-job"]
    assert recovered["status"] == "unknown"
    assert recovered["phase"] == "recovery_required"
    assert recovered["backup_sha256"] == BACKUP_HASH
    assert restarted.flash_locks["lab:esp"] == "uncertain-job"


async def test_partial_metadata_never_erases_the_known_backup(rig):
    rig.coord.job_report("lab", dict(
        job_id="uncertain-job", device_id="lab:esp", status="unknown", progress=42,
        message="Partial diagnostic", backup_sha256=None, integrity="failed",
    ))
    assert rig.job["backup_sha256"] == BACKUP_HASH
    assert rig.job["rollback_status"] == "ready"
    assert rig.job["integrity"] == "failed"
    with pytest.raises(ValueError):
        rig.coord.job_report("lab", report(backup_sha256="c" * 64))
    assert rig.job["backup_sha256"] == BACKUP_HASH


async def test_partial_absent_backup_state_does_not_remove_restore_eligibility(rig):
    rig.coord.job_report("lab", dict(
        job_id="uncertain-job", device_id="lab:esp", status="unknown", progress=42,
        message="Partial legacy defaults", rollback_status="none", backup_sha256=None,
    ))
    assert rig.job["rollback_status"] == "ready"
    assert rig.job["backup_sha256"] == BACKUP_HASH


@pytest.mark.parametrize("rollback_status", ["none", "unavailable"])
@pytest.mark.parametrize("reconciliation", [False, True])
@pytest.mark.parametrize("metadata", [
    {"backup_sha256": BACKUP_HASH},
    {"backup_sha256": None},
    {"phase": "recovery_required", "integrity": "pending", "backup_sha256": None},
    {"phase": "recovery_required", "integrity": "pending"},
])
async def test_partial_backup_disposition_cannot_enable_later_terminal_or_manual_clear(
    rig, rollback_status, reconciliation, metadata,
):
    payload = dict(
        job_id="uncertain-job", device_id="lab:esp", status="unknown", progress=42,
        message="Incomplete backup disposition", rollback_status=rollback_status,
    ) | metadata
    if reconciliation:
        rig.coord.disconnect(rig.agent)
        replacement = Agent("lab", "Lab", True, rig.socket)
        await rig.coord.attach(replacement, [{**descriptor(), "online": False}], [payload])
    else:
        rig.coord.job_report("lab", payload)
    assert rig.job["rollback_status"] == "ready"
    assert rig.job["backup_sha256"] == BACKUP_HASH
    rig.coord.job_report("lab", dict(
        job_id="uncertain-job", device_id="lab:esp", status="failed", progress=100, message="Legacy terminal",
    ))
    assert rig.job["status"] == "unknown"
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"
    response = await rig.client.post(ROLLBACK_URL.replace("rollback", "resolve"), json=ATTESTATION)
    assert response.status_code == 409


@pytest.mark.parametrize("rollback_status", ["none", "unavailable"])
@pytest.mark.parametrize("reconciliation", [False, True])
async def test_complete_matching_backup_disposition_is_accepted(rig, rollback_status, reconciliation):
    rig.coord.job_report("lab", report(rollback_status=rollback_status), reconciliation=reconciliation)
    assert rig.job["status"] == "unknown"
    assert rig.job["rollback_status"] == rollback_status
    assert rig.job["backup_sha256"] == BACKUP_HASH
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


async def test_legacy_completion_does_not_invent_readback_verification(rig):
    for key in ("phase", "integrity", "rollback_status", "backup_sha256"):
        rig.job.pop(key)
    rig.coord.job_report("lab", dict(
        job_id="uncertain-job", device_id="lab:esp", status="succeeded", progress=100, message="Legacy done",
    ))
    assert rig.job["status"] == "succeeded"
    assert rig.job.get("integrity") != "verified"
    assert "lab:esp" not in rig.coord.flash_locks


async def test_rollback_requires_current_operator_and_literal_idle_attestation(rig):
    rig.client.cookies.clear()
    assert (await rig.client.post(ROLLBACK_URL, json=ATTESTATION)).status_code == 401
    await rig.client.post("/api/auth/demo", json={"role": "viewer"})
    assert (await rig.client.post(ROLLBACK_URL, json=ATTESTATION)).status_code == 403
    await rig.client.post("/api/auth/demo", json={"role": "operator"})
    for value in (False, 1, "true", None):
        response = await rig.client.post(ROLLBACK_URL, json={"confirm_hardware_idle": value})
        assert response.status_code == 422
    assert rig.socket.frames == []


@pytest.mark.parametrize("changes", [
    {"status": "succeeded"}, {"status": "running"}, {"rollback_status": "none"},
    {"rollback_status": "running"}, {"rollback_status": "unavailable"}, {"backup_sha256": None},
    {"device_id": "lab:other"},
])
async def test_rollback_refuses_historical_unavailable_or_mismatched_job(rig, changes):
    rig.job.update(changes)
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 409
    assert rig.socket.frames == []


async def test_rollback_dispatch_fences_lease_and_works_with_quarantined_offline_port(rig):
    old_epoch = rig.store.next_epoch("lab:esp")
    rig.coord.leases["lab:esp"] = dict(
        token=rig.token, user_id=rig.user["id"], name=rig.user["name"], epoch=old_epoch, expires=time.time() + 30,
    )
    before = time.time()
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    frame = rig.socket.frames[-1]
    assert frame["type"] == "rollback"
    assert frame["device_id"] == "lab:esp" and frame["job_id"] == "uncertain-job"
    assert frame["epoch"] > old_epoch
    assert frame["connection_id"] == rig.agent.connection_id
    assert frame["confirm_hardware_idle"] is True
    assert frame["command_id"]
    assert before * 1000 < frame["expires_at_ms"] <= (time.time() + 0.03) * 1000
    assert rig.coord.get("lab:esp")["controller"] is None
    assert response.json()["status"] == "running"
    assert response.json()["phase"] == "rolling_back"
    assert response.json()["rollback_status"] == "running"
    assert response.json()["backup_sha256"] == BACKUP_HASH
    assert (await rig.client.post(ROLLBACK_URL, json=ATTESTATION)).status_code == 409
    assert len(rig.socket.frames) == 1


async def test_minima_manual_rollback_requires_and_forwards_physical_reset_confirmation(rig):
    rig.coord.devices["lab:esp"].update(board="Arduino Uno R4 Minima", simulated=False)
    for body in (ATTESTATION, {**ATTESTATION, "confirm_minima_reset": 1}):
        assert (await rig.client.post(ROLLBACK_URL, json=body)).status_code == 422
        assert not rig.socket.frames
    response = await rig.client.post(ROLLBACK_URL, json={**ATTESTATION, "confirm_minima_reset": True})
    assert response.status_code == 202
    assert rig.socket.frames[-1]["confirm_minima_reset"] is True


async def test_micro_manual_restore_requires_same_board_attestation(rig):
    rig.coord.devices["lab:esp"].update(board="Arduino Micro", simulated=False)
    for extra in ({}, {"confirm_micro_same_board": False}, {"confirm_micro_same_board": 1},
                  {"confirm_minima_reset": True}):
        assert (await rig.client.post(ROLLBACK_URL, json={**ATTESTATION, **extra})).status_code == 422
        assert not rig.socket.frames
    accepted = await rig.client.post(ROLLBACK_URL, json={**ATTESTATION, "confirm_micro_same_board": True})
    assert accepted.status_code == 202
    assert rig.socket.frames[-1]["confirm_micro_same_board"] is True


async def test_rollback_requires_connected_agent_and_matching_current_lock(rig):
    rig.coord.jobs["different-job"] = unknown_job(id="different-job")
    rig.coord.flash_locks["lab:esp"] = "different-job"
    assert (await rig.client.post(ROLLBACK_URL, json=ATTESTATION)).status_code == 409
    rig.coord.flash_locks["lab:esp"] = "uncertain-job"
    rig.coord.disconnect(rig.agent)
    assert (await rig.client.post(ROLLBACK_URL, json=ATTESTATION)).status_code == 503
    assert rig.socket.frames == []


@pytest.mark.parametrize("action,expected", [("revoke", 401), ("demote", 403)])
async def test_queued_restore_rechecks_authority_after_taking_device_lock(rig, action, expected):
    lock = rig.coord.locks["lab:esp"]
    await lock.acquire()
    task = asyncio.create_task(rig.client.post(ROLLBACK_URL, json=ATTESTATION))
    try:
        # The route must queue before its account is changed.
        for _ in range(100):
            if lock._waiters or task.done():
                break
            await asyncio.sleep(0)
        assert lock._waiters, "Rollback did not acquire the device operation lock"
        if action == "revoke":
            rig.store.revoke(rig.token)
        else:
            with rig.store.db:
                rig.store.db.execute("UPDATE users SET role='viewer' WHERE id=?", (rig.user["id"],))
    finally:
        lock.release()
    assert (await task).status_code == expected
    assert rig.socket.frames == []


async def test_missing_rollback_ack_retains_unknown_lock_and_blocks_manual_clear(rig):
    rig.socket.reply = None
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    assert response.json()["status"] == "unknown"
    assert response.json()["phase"] == "recovery_required"
    assert response.json()["rollback_status"] == "running"
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"
    assert (await rig.client.post(ROLLBACK_URL, json=ATTESTATION)).status_code == 409
    assert (await rig.client.post(ROLLBACK_URL.replace("rollback", "resolve"), json=ATTESTATION)).status_code == 409


@pytest.mark.parametrize("ack", [True, False, None])
async def test_restoration_terminal_before_ack_is_not_downgraded(rig, ack):
    rig.socket.reply = ack
    rig.socket.before_ack = lambda: rig.coord.job_report("lab", report(
        status="failed", phase="completed", rollback_status="succeeded", integrity="failed", progress=100,
        message="Previous partition restored and verified",
    ))
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    assert response.json()["status"] == "failed"
    assert response.json()["rollback_status"] == "succeeded"
    assert response.json()["message"] == "Previous partition restored and verified"
    assert response.json()["integrity"] == "failed"
    assert "lab:esp" not in rig.coord.flash_locks


async def test_stale_upload_completion_cannot_unlock_an_active_restore(rig):
    rig.socket.before_ack = lambda: rig.coord.job_report("lab", report(
        status="succeeded", phase="completed", integrity="verified", rollback_status="ready", progress=100,
    ))
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    assert response.json()["status"] == "running"
    assert response.json()["rollback_status"] == "running"
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


async def test_legacy_terminal_report_cannot_clear_known_backup_uncertainty(rig):
    rig.coord.job_report("lab", dict(
        job_id="uncertain-job", device_id="lab:esp", status="failed", progress=40, message="Legacy terminal",
    ))
    assert rig.job["status"] == "unknown"
    assert rig.job["backup_sha256"] == BACKUP_HASH
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


@pytest.mark.parametrize("metadata", [
    {"phase": "completed"},
    {"integrity": "failed"},
    {"rollback_status": "ready"},
    {"rollback_status": "succeeded"},
    {"backup_sha256": BACKUP_HASH},
    {"status": "succeeded", "integrity": "verified"},
    {"phase": "completed", "integrity": "failed", "rollback_status": "succeeded"},
    {"phase": "completed", "integrity": "failed", "backup_sha256": BACKUP_HASH},
    {"phase": "completed", "rollback_status": "succeeded", "backup_sha256": BACKUP_HASH},
    {"integrity": "failed", "rollback_status": "succeeded", "backup_sha256": BACKUP_HASH},
    {"phase": "completed", "integrity": "failed", "rollback_status": "succeeded", "backup_sha256": None},
])
@pytest.mark.parametrize("reconciliation", [False, True])
async def test_partial_terminal_report_cannot_clear_pending_backup(rig, metadata, reconciliation):
    previous = dict(rig.job)
    rig.coord.job_report("lab", dict(
        job_id="uncertain-job", device_id="lab:esp", status="failed", progress=100,
        message="Incomplete terminal evidence",
    ) | metadata, reconciliation=reconciliation)
    assert rig.job == previous
    assert rig.store.jobs("lab:esp")[0] == previous
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


@pytest.mark.parametrize("terminal", [
    {"status": "succeeded", "integrity": "verified", "rollback_status": "ready"},
    {"status": "failed", "integrity": "failed", "rollback_status": "succeeded"},
])
@pytest.mark.parametrize("reconciliation", [False, True])
async def test_complete_terminal_evidence_can_release_pending_backup_lock(rig, terminal, reconciliation):
    rig.coord.job_report("lab", report(
        **terminal, phase="completed", progress=100,
    ), reconciliation=reconciliation)
    assert rig.job["status"] == terminal["status"]
    assert rig.job["rollback_status"] == terminal["rollback_status"]
    assert rig.job["backup_sha256"] == BACKUP_HASH
    assert "lab:esp" not in rig.coord.flash_locks


@pytest.mark.parametrize("rollback_status", ["ready", "running", "failed"])
async def test_manual_clear_cannot_bypass_a_pending_backup(rig, rollback_status):
    rig.job["rollback_status"] = rollback_status
    response = await rig.client.post(ROLLBACK_URL.replace("rollback", "resolve"), json=ATTESTATION)
    assert response.status_code == 409
    assert rig.socket.frames == []


async def test_reconnect_journal_restores_retry_eligibility_after_lost_dispatch(rig):
    rig.socket.reply = None
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    rig.coord.disconnect(rig.agent)
    replacement = Agent("lab", "Lab", True, rig.socket)
    await rig.coord.attach(replacement, [{**descriptor(), "online": False}], [report(rollback_status="failed")])
    assert rig.job["status"] == "unknown" and rig.job["rollback_status"] == "failed"
    assert rig.job["backup_sha256"] == BACKUP_HASH
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


async def test_negative_ack_retains_retryable_backup_and_unknown_lock(rig):
    rig.job["rollback_status"] = "failed"
    rig.socket.reply = False
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    assert response.json()["status"] == "unknown"
    assert response.json()["rollback_status"] == "failed"
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


@pytest.mark.parametrize("ack", [True, False])
async def test_definitive_restore_failure_before_ack_is_not_relabelled_running(rig, ack):
    rig.socket.reply = ack
    rig.socket.before_ack = lambda: rig.coord.job_report("lab", report(
        status="unknown", phase="recovery_required", rollback_status="failed", message="Restore read-back failed",
    ))
    response = await rig.client.post(ROLLBACK_URL, json=ATTESTATION)
    assert response.status_code == 202
    assert response.json()["status"] == "unknown"
    assert response.json()["rollback_status"] == "failed"
    assert response.json()["message"] == "Restore read-back failed"
    assert rig.coord.flash_locks["lab:esp"] == "uncertain-job"


def test_superseded_agent_socket_cannot_complete_a_replacement_connections_restore(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        login(client)
        with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as old:
            hello(old)
            coord = app.state.coordinator
            job = unknown_job()
            coord.jobs[job["id"]] = job
            coord.flash_locks["lab:esp"] = job["id"]
            app.state.store.save_job(job)
            # Keep the old receive loop open while recreating the coordinator's
            # heartbeat timeout / replacement connection scheduling boundary.
            client.portal.call(coord.disconnect, coord.agents["lab"])
            with client.websocket_connect("/ws/agent/lab", headers={"Authorization": "Bearer secret"}) as new:
                hello(new, jobs=[report()])
                response, frame = acknowledged_request(client, new, "post", ROLLBACK_URL, json=ATTESTATION)
                assert response.status_code == 202 and frame["type"] == "rollback"
                old.send_json({"type": "flash_status", **report(
                    status="failed", phase="completed", rollback_status="succeeded", message="Old completion",
                )})
                old.send_json({"type": "heartbeat"})
                with pytest.raises(WebSocketDisconnect):
                    old.receive_json()
                current = client.get("/api/devices/lab:esp/firmware").json()["jobs"][0]
                assert current["status"] == "running"
                assert current["rollback_status"] == "running"
                assert coord.flash_locks["lab:esp"] == job["id"]
