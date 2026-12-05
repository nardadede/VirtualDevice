import asyncio
import time

import pytest

from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.journal import FlashJournal
from virtualdevice.agent.runtime import Agent


@pytest.mark.asyncio
async def test_interrupted_flash_quarantines_port_until_exact_attested_recovery(tmp_path):
    journal = FlashJournal(tmp_path, "lab")
    journal.put("unknown-a", "lab:sim-esp32", "running", 35, "Programming")
    journal.put("unknown-b", "lab:sim-esp32", "running", 70, "Programming")
    journal.close()
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
    device = agent.devices["lab:sim-esp32"]
    await agent.start()
    try:
        await asyncio.sleep(0.08)
        assert device.quarantined and not device.adapter.online
        assert not device.descriptor()["online"] and device.buffer.last_seq == 0
        agent.connected("current")
        common = {"type":"control", "connection_id":"current", "device_id":device.id,
                  "expires_at_ms":int(time.time()*1000)+10000}
        assert not (await agent.handle({**common, "command_id":"acquire", "epoch":1, "active":True}))["ok"]
        assert (await agent.handle({**common, "command_id":"ordinary-release", "epoch":2, "active":False}))["ok"]
        assert device.quarantined
        for job_id in (None, "nonexistent"):
            assert not (await agent.handle({**common, "command_id":str(job_id), "epoch":3, "active":False, "verify_idle":True, "job_id":job_id}))["ok"]
        await device.lock.acquire()
        try:
            assert not (await agent.handle({**common, "command_id":"busy", "epoch":3, "active":False, "verify_idle":True, "job_id":"unknown-a"}))["ok"]
        finally:
            device.lock.release()
        assert (await agent.handle({**common, "command_id":"recover-a", "epoch":3, "active":False, "verify_idle":True, "job_id":"unknown-a"}))["ok"]
        assert device.quarantined and agent.journal.jobs["unknown-b"]["status"] == "unknown"
        assert (await agent.handle({**common, "command_id":"recover-b", "epoch":4, "active":False, "verify_idle":True, "job_id":"unknown-b"}))["ok"]
        assert not device.quarantined
        await asyncio.sleep(0.08)
        assert device.adapter.online and device.buffer.last_seq > 0
        assert "unverified" in agent.journal.jobs["unknown-b"]["message"]
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_unknown_job_for_another_device_cannot_clear_quarantine(tmp_path):
    journal = FlashJournal(tmp_path, "lab")
    journal.put("other", "lab:sim-monitor", "unknown", 35, "Unknown")
    journal.put("esp", "lab:sim-esp32", "unknown", 35, "Unknown")
    journal.close()
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
    agent.connected("current")
    ack = await agent.handle({"type":"control", "connection_id":"current", "device_id":"lab:sim-esp32", "epoch":1,
                              "active":False, "verify_idle":True, "job_id":"other", "command_id":"recover", "expires_at_ms":0})
    assert not ack["ok"] and agent.devices["lab:sim-esp32"].quarantined
    await agent.stop()


@pytest.mark.asyncio
async def test_attested_missing_journal_recovery_confirms_only_local_idle(tmp_path):
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
    agent.connected("current")
    device = agent.devices["lab:sim-esp32"]
    # The physical device can be offline while its Agent is connected; the
    # operator attestation covers external hardware/programmer idle state.
    device.adapter.online = False
    ack = await agent.handle({"type":"control", "connection_id":"current", "device_id":device.id, "epoch":1,
                              "active":False, "verify_idle":True, "job_id":"never-delivered", "command_id":"recover", "expires_at_ms":0})
    assert ack["ok"]
    assert "idle" in ack["message"] and "no journal" in ack["message"]
    assert not device.quarantined and not device.active and not device.adapter.online
    assert agent.journal.jobs == {}
    await agent.stop()


@pytest.mark.asyncio
async def test_missing_journal_recovery_rejects_invalid_ids_or_busy_device(tmp_path):
    agent = Agent(AgentConfig(server="ws://127.0.0.1:8000", agent_id="lab", name="Lab", token="key", simulate=True, state_dir=tmp_path))
    agent.connected("current")
    device = agent.devices["lab:sim-esp32"]
    common = {"type":"control", "connection_id":"current", "device_id":device.id, "epoch":1,
              "active":False, "verify_idle":True, "expires_at_ms":0}
    for index, job_id in enumerate((None, "", "x"*129, 12)):
        assert not (await agent.handle({**common, "job_id":job_id, "command_id":str(index)}))["ok"]
    await device.lock.acquire()
    try:
        assert not (await agent.handle({**common, "job_id":"missing", "command_id":"busy"}))["ok"]
    finally:
        device.lock.release()
    await agent.stop()
