import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from virtualdevice.server.config import Settings
from virtualdevice.server.coordinator import Agent, Coordinator
from virtualdevice.server.heartbeat import HeartbeatSettings
from virtualdevice.server.store import Store


def test_heartbeat_policy_survives_a_coordinator_restart(tmp_path):
    database = str(tmp_path / "server.sqlite")
    store = Store(database)
    try:
        coordinator = Coordinator(Settings(), store)
        defaults = coordinator.heartbeat_settings()
        assert defaults.model_dump() == {"interval_seconds": 10, "timeout_seconds": 30}
        custom = HeartbeatSettings(interval_seconds=20, timeout_seconds=80)
        assert coordinator.update_heartbeat(custom) == custom
    finally:
        store.close()

    reopened = Store(database)
    try:
        coordinator = Coordinator(Settings(), reopened)
        assert coordinator.heartbeat_settings().model_dump() == {"interval_seconds": 20, "timeout_seconds": 80}
    finally:
        reopened.close()


async def test_shortening_heartbeat_keeps_slow_agent_alive_until_its_next_ack():
    store = Store(":memory:")
    coordinator = Coordinator(Settings(), store)
    socket = SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())
    maintenance = None
    try:
        coordinator.update_heartbeat(HeartbeatSettings(interval_seconds=30, timeout_seconds=90))
        agent = Agent("lab", "Lab", False, socket, heartbeat_settings_supported=True)
        await coordinator.attach(agent, [], [])
        assert socket.send_json.call_args.args[0]["heartbeat"] == {"interval_seconds": 30, "timeout_seconds": 90}

        coordinator.update_heartbeat(HeartbeatSettings(interval_seconds=5, timeout_seconds=30))
        agent.seen = time.monotonic() - 31
        maintenance = asyncio.create_task(coordinator.maintenance())
        await asyncio.sleep(0.6)
        assert coordinator.agents[agent.id] is agent

        agent.seen = time.monotonic()
        await coordinator.send(agent, coordinator.heartbeat_ack(agent))
        assert socket.send_json.call_args.args[0]["heartbeat"] == {"interval_seconds": 5, "timeout_seconds": 30}

        agent.seen = time.monotonic() - 31
        async with asyncio.timeout(2):
            while agent.id in coordinator.agents:
                await asyncio.sleep(0.05)
        assert store.activity(1)[0]["message"] == "Heartbeat timeout (no Agent messages for 30 seconds)"
    finally:
        if maintenance is not None:
            maintenance.cancel()
            await asyncio.gather(maintenance, return_exceptions=True)
        store.close()
