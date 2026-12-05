import asyncio
import base64
import hashlib
import subprocess
import sys
import time

import pytest

from virtualdevice.agent.buffer import SerialBuffer, LineParser
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.journal import FlashJournal
from virtualdevice.agent.runtime import Agent


def frame(agent, kind, **fields):
    return {"type": kind, "connection_id": agent.connection_id, "device_id": "lab:sim-esp32", "epoch": 1,
            "command_id": fields.pop("command_id", kind), "expires_at_ms": int(time.time() * 1000) + 10000, **fields}


@pytest.fixture
def agent(tmp_path):
    return Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="private", simulate=True, state_dir=tmp_path))


def test_bounded_replay_has_gap_and_stable_sequence():
    buf = SerialBuffer("lab:a", capacity=2)
    for i in range(3):
        buf.append("rx", str(i))
    records, gap = buf.replay(buf.stream_id, 0)
    assert gap and [r["seq"] for r in records] == [2, 3]
    assert buf.replay(buf.stream_id, 2)[0][0]["text"] == "2"
    assert buf.replay("previous-process", 99)[1]


def test_parser_bounds_lines_and_only_extracts_finite_numeric_telemetry():
    parser = LineParser(max_line=16)
    assert parser.feed(b"a\xff\r\n") == [("a\ufffd", False)]
    assert parser.feed(b"x" * 30 + b"\nnext\n") == [("x" * 16, True), ("next", False)]
    assert SerialBuffer.telemetry('{"t": 22.5, "b": true, "bad": NaN, "s": "x"}') == {"t": 22.5}


def test_telemetry_huge_integer_cannot_crash_reader():
    assert SerialBuffer.telemetry('{"huge":' + '9' * 1000 + ',"ok":2}') == {"ok": 2}


@pytest.mark.asyncio
async def test_revoked_epoch_cannot_reactivate_and_verify_idle_rejects_flash(agent):
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    assert (await agent.handle(frame(agent, "control", epoch=2, active=False, command_id="release")))["ok"]
    assert not (await agent.handle(frame(agent, "control", epoch=2, active=True, command_id="revive")))["ok"]
    device = agent.devices["lab:sim-esp32"]
    device.flashing = True
    assert not (await agent.handle(frame(agent, "control", epoch=3, active=False, verify_idle=True, command_id="resolve")))["ok"]


@pytest.mark.asyncio
async def test_deadline_checked_again_after_serial_lock_wait(agent):
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    device = agent.devices["lab:sim-esp32"]
    await device.lock.acquire()
    command = frame(agent, "command", text="led on", line_ending="lf", expires_at_ms=int(time.time()*1000)+20)
    pending = asyncio.create_task(agent.handle(command))
    await asyncio.sleep(0.04)
    device.lock.release()
    assert not (await pending)["ok"]
    assert not device.adapter.led


@pytest.mark.asyncio
async def test_wall_clock_rollback_does_not_extend_local_control_lease(agent, monkeypatch):
    agent.connected("new")
    monotonic_now = 100.0
    wall_now = time.time()
    monkeypatch.setattr("virtualdevice.agent.runtime.time.monotonic", lambda: monotonic_now)
    await agent.handle(frame(agent, "control", active=True))
    monotonic_now = 111.0
    monkeypatch.setattr("virtualdevice.agent.runtime.time.time", lambda: wall_now - 60)
    result = await agent.handle(frame(agent, "command", text="led on", line_ending="lf"))
    assert not result["ok"]
    assert not agent.devices["lab:sim-esp32"].adapter.led


@pytest.mark.asyncio
async def test_control_keepalive_same_epoch_and_duplicate_command_writes_once(agent):
    agent.connected("new")
    assert (await agent.handle(frame(agent, "control", active=True)))["ok"]
    assert (await agent.handle(frame(agent, "control", active=True, command_id="renew")))["ok"]
    command = frame(agent, "command", text="ping", line_ending="lf")
    assert (await agent.handle(command))["ok"]
    assert (await agent.handle(command))["ok"]
    assert [r["text"] for r in agent.devices["lab:sim-esp32"].buffer.records if r["direction"] == "tx"] == ["ping"]


@pytest.mark.asyncio
async def test_old_connection_epoch_deadline_and_disconnect_cannot_execute(agent):
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    command = frame(agent, "command", text="led on", line_ending="lf")
    for changed in ({"connection_id": "old"}, {"epoch": 0}, {"expires_at_ms": 0}):
        assert not (await agent.handle({**command, **changed}))["ok"]
    agent.disconnected()
    assert not (await agent.handle(command))["ok"]
    assert not agent.devices["lab:sim-esp32"].adapter.led


@pytest.mark.asyncio
async def test_requested_serial_write_proof_identifies_exact_tx_record(agent):
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    plain = await agent.handle(frame(agent, "command", command_id="earlier", text="ping", line_ending="lf"))
    request = frame(agent, "command", command_id="probed", text="ping", line_ending="lf", trace_serial=True)
    ack = await agent.handle(request)
    tx = agent.devices["lab:sim-esp32"].buffer.records[-1]
    assert "serial_write" not in plain
    assert tx["direction"] == "tx" and tx["text"] == "ping"
    assert ack["serial_write"] == {"stream_id": tx["stream_id"], "seq": tx["seq"]}
    assert (await agent.handle(request))["serial_write"] == ack["serial_write"]


@pytest.mark.asyncio
async def test_flash_digest_rejected_before_started_and_survives_disconnect(agent):
    agent.connected("new")
    await agent.handle(frame(agent, "control", active=True))
    data = b'VD-SIM\n{"name":"Demo", "version":"2"}'
    request = frame(agent, "flash", job_id="job-1", filename="demo.bin", sha256=hashlib.sha256(data).hexdigest(), content_b64=base64.b64encode(data).decode())
    assert not (await agent.handle({**request, "sha256": "0" * 64}))["ok"]
    request["command_id"] = "valid-flash"
    assert (await agent.handle(request))["ok"]
    assert agent.journal.jobs["job-1"]["status"] == "running"
    agent.disconnected()
    await asyncio.gather(*agent.flash_tasks)
    assert agent.journal.jobs["job-1"]["status"] == "succeeded"
    assert agent.devices["lab:sim-esp32"].adapter.version == "2"
    assert agent.hello()["jobs"][0]["job_id"] == "job-1"


def test_running_journal_recovers_as_interrupted(tmp_path):
    journal = FlashJournal(tmp_path, "lab")
    journal.put("job-a", "lab:a", "running", 15, "Programming")
    journal.close()
    restarted = FlashJournal(tmp_path, "lab")
    assert restarted.jobs["job-a"]["status"] == "unknown"
    assert "interrupt" in restarted.jobs["job-a"]["message"].lower()
    journal.close()
    restarted.close()


def test_flash_journal_survives_actual_abrupt_process_exit(tmp_path):
    script = "from virtualdevice.agent.journal import FlashJournal; import sys,os; j=FlashJournal(sys.argv[1],'lab');j.put('crashed','lab:sim-esp32','running',35,'Programming');os._exit(0)"
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True, timeout=10)
    journal = FlashJournal(tmp_path, "lab")
    assert journal.jobs["crashed"]["status"] == "unknown"
    assert "interrupt" in journal.jobs["crashed"]["message"].lower()
    journal.close()


def test_state_directory_rejects_other_agent_identity(tmp_path):
    first = FlashJournal(tmp_path, "first")
    first.close()
    with pytest.raises(ValueError, match="different Agent"):
        FlashJournal(tmp_path, "second")


def test_journal_retains_active_jobs_and_bounded_terminal_history(tmp_path):
    journal = FlashJournal(tmp_path, "lab")
    journal.put("active", "lab:a", "running", 10, "Programming")
    journal.put("unresolved", "lab:b", "unknown", 10, "Unknown")
    for index in range(520):
        journal.put(str(index), "lab:a", "succeeded", 100, "Done")
    assert len(journal.jobs) == 514
    assert journal.jobs["active"]["status"] == "running"
    assert journal.jobs["unresolved"]["status"] == "unknown"
    assert "519" in journal.jobs and "0" not in journal.jobs
    journal.close()


def test_remote_plaintext_and_unsafe_identity_rejected(tmp_path):
    with pytest.raises(ValueError):
        AgentConfig(server="ws://lab.example:8000", agent_id="lab", name="Lab", token="x", state_dir=tmp_path)
    with pytest.raises(ValueError):
        AgentConfig(server="wss://lab.example", agent_id="../lab", name="Lab", token="x", state_dir=tmp_path)
