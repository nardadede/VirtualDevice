import asyncio
import errno
from hashlib import sha256
from types import SimpleNamespace

import pytest
from serial import SerialException

from virtualdevice.agent.__main__ import parser
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.port_lock import PortInUse, PortRecoveryRequired
from virtualdevice.agent.runtime import Agent
from virtualdevice.server.models import Descriptor


STLINK = "0670FF515153807567125137"
MINIMA_UID = "0123456789ABCDEF0123456789ABCDEF"


def usb(port, serial, vid=0x10C4, pid=0xEA60, *, location=None):
    return SimpleNamespace(device=port, serial_number=serial, description="USB serial", vid=vid, pid=pid,
                           location=location)


def configured(tmp_path, *boards, **options):
    return AgentConfig(server="ws://localhost", agent_id="lab", name="Lab", token="token",
                       state_dir=tmp_path, boards=tuple(boards), **options)


def test_repeatable_board_cli_and_validation(tmp_path):
    args = parser().parse_args(["--server", "ws://localhost", "--id", "lab", "--name", "lab",
        "--state-dir", str(tmp_path), "--board", "esp32=A", "--board", f"nucleo-f446re={STLINK}"])
    assert args.boards == ["esp32=A", f"nucleo-f446re={STLINK}"]
    for invalid in (("auto=A",), ("esp32=",), ("esp32=A", "esp32=A"),
                    ("esp32=A", "nucleo-f446re=A"), ("nucleo-f446re=invalid",)):
        with pytest.raises(ValueError):
            configured(tmp_path, *invalid)


def test_auto_boards_cli_does_not_reuse_fixed_flash_port(tmp_path):
    args = parser().parse_args(["--server", "ws://localhost", "--id", "lab", "--name", "Lab",
                               "--state-dir", str(tmp_path), "--auto-boards"])
    assert args.auto_boards and not args.boards
    with pytest.raises(ValueError, match="flash-port"):
        configured(tmp_path, auto_boards=True, flash_port="COM3")


async def test_auto_boards_detect_cards_as_they_change_and_keep_existing_history_keys(tmp_path, monkeypatch):
    ports = []
    dfu = set()
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    monkeypatch.setattr("virtualdevice.agent.runtime.minima_dfu.dfu_serials", lambda: dfu)
    agent = Agent(configured(tmp_path, auto_boards=True))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        assert not agent.devices

        ports.append(usb("COM7", None, 0x2341, 0x8037, location="1-3:x.0"))
        await agent.discover()
        micro, = agent.devices.values()
        assert micro.id == "lab:" + sha256(b"micro/1-3").hexdigest()[:16]
        assert micro.board == "Arduino Micro" and micro.descriptor()["flash_supported"]
        micro.active = True

        ports[:] = [usb("COM9", None, 0x2341, 0x0037, location="1-3"),
                    usb("COM7", MINIMA_UID.lower(), 0x2341, 0x0069),
                    usb("COM4", "UNO-A", 0x2341, 0x0043)]
        await agent.discover()
        _, minima, uno = agent.devices.values()
        assert not micro.active and micro.descriptor()["port"] == "caterina://COM9"
        assert micro.descriptor()["serial_state"] == "bootloader"
        assert (minima.board, minima.adapter.uid, minima.port) == ("Arduino Uno R4 Minima", MINIMA_UID, "COM7")
        assert uno.board == "Arduino Uno R3" and uno.descriptor()["flash_supported"]

        ports[:] = [usb("COM5", None, 0x2341, 0x8037, location="1-3:1.0")]
        dfu.add(MINIMA_UID)
        await agent.discover()
        assert len(agent.devices) == 3
        assert micro.present and micro.port == "COM5"
        assert minima.present and minima.adapter.dfu_only and minima.port == "dfu://" + MINIMA_UID
        assert minima.descriptor()["serial_state"] == "bootloader"
        assert not uno.present
        assert uno.descriptor()["serial_state"] == "not_present"
    finally:
        await agent.stop()


@pytest.mark.parametrize(("start_error", "expected"), [
    (PermissionError(errno.EACCES, "permission denied"), "access_denied"),
    (SerialException(errno.EBUSY, "port busy"), "port_busy"),
    (SerialException(errno.EAGAIN, "Could not exclusively lock port COM7"), "port_busy"),
    (SerialException("could not open port 'COM7': PermissionError(13, 'Zugriff verweigert', None, 5)"), "access_denied"),
    (SerialException("could not open port 'COM7': PermissionError(13, 'localized', None, 32)"), "port_busy"),
    (PortInUse("Serial port is already in use by another Agent"), "port_busy"),
    (PortRecoveryRequired("Serial port firmware outcome is unknown"), "recovery_required"),
    (OSError(errno.EIO, "arbitrary error with internal path"), "serial_error"),
])
async def test_agent_reports_bounded_serial_open_failure_and_clears_on_reconnect(tmp_path, monkeypatch, start_error, expected):
    ports = [usb("COM7", None)]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(configured(tmp_path))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    await agent.discover()
    device, = agent.devices.values()
    assert device.descriptor()["serial_state"] == "opening"
    agent.connected("conn")

    async def open_port():
        if start_error:
            raise start_error
        device.adapter.serial = SimpleNamespace(is_open=True, close=lambda: None)

    monkeypatch.setattr(device.adapter, "open", open_port)

    async def capture_state():
        agent.running = True
        reader = asyncio.create_task(agent._read_loop(device))
        try:
            async with asyncio.timeout(2):
                while (event := await agent.events.get())["type"] != "devices":
                    pass
            return event["devices"][0]
        finally:
            agent.running = False
            await reader

    try:
        blocked = await capture_state()
        assert not blocked["online"] and blocked["serial_state"] == expected
        assert Descriptor.model_validate(blocked).serial_state == expected
        assert str(start_error) not in repr(blocked)

        ports.clear()
        await agent.discover()
        assert device.descriptor()["serial_state"] == "not_present"
        ports.append(usb("COM7", None))
        await agent.discover()
        assert device.descriptor()["serial_state"] == "opening"

        while not agent.events.empty():
            agent.events.get_nowait()
        start_error = None
        restored = await capture_state()
        assert restored["online"] and restored["serial_state"] == "ready"
        legacy = {key: value for key, value in restored.items() if key != "serial_state"}
        assert Descriptor.model_validate(legacy).serial_state is None
    finally:
        await agent.stop()


async def test_auto_boards_keeps_ambiguous_hardware_serial_only_and_honors_manual_profile(tmp_path, monkeypatch):
    ports = [usb("COM1", "BRIDGE"), usb("COM2", STLINK, 0x0483, 0x374B),
             usb("COM3", "DUP", 0x2341, 0x0043), usb("COM4", "DUP", 0x2341, 0x0043),
             usb("COM5", "not-a-chip-uid", 0x2341, 0x0069),
             usb("COM6", None, 0x2341, 0x8037, location="1-2"),
             usb("COM7", None, 0x2341, 0x0037, location="1-2")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    monkeypatch.setattr("virtualdevice.agent.runtime.minima_dfu.dfu_serials", set)
    agent = Agent(configured(tmp_path, f"nucleo-f446re={STLINK}", auto_boards=True))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        assert {d.port for d in agent.devices.values()} == {f"COM{i}" for i in range(1, 7)}
        assert [(d.port, d.board) for d in agent.devices.values() if d.descriptor()["flash_supported"]] == [
            ("COM2", "STM32 NUCLEO-F446RE"),
        ]
    finally:
        await agent.stop()


async def test_auto_minima_dfu_with_port_filter_only_tracks_known_or_recovering_devices(tmp_path, monkeypatch):
    other_uid = "F" * 32
    ports = [usb("COM7", MINIMA_UID, 0x2341, 0x0069)]
    dfu = {other_uid}
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    monkeypatch.setattr("virtualdevice.agent.runtime.minima_dfu.dfu_serials", lambda: dfu)
    config = configured(tmp_path, auto_boards=True, ports=("COM7",))
    agent = Agent(config)
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        board, = agent.devices.values()
        assert board.port == "COM7"
        agent.journal.put("unfinished-job", board.id, "unknown", 40, "Interrupted")
    finally:
        await agent.stop()

    ports.clear()
    dfu.add(MINIMA_UID)
    agent = Agent(config)
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        recovering, = agent.devices.values()
        assert recovering.id == board.id and recovering.port == "dfu://" + MINIMA_UID
        assert recovering.quarantined and not recovering.descriptor()["online"]
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_discovery_running_agent_switches_family_and_follows_usb_serial(tmp_path, monkeypatch):
    ports = [usb("COM3", "ESP-A"), usb("COM4", STLINK, 0x0483, 0x374B), usb("COM6", None)]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(configured(tmp_path, "esp32=ESP-A", f"nucleo-f446re={STLINK}"))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        esp, stm, generic = agent.devices.values()
        assert (esp.board, esp.flash_offset) == ("ESP32", 0x10000)
        assert (stm.board, stm.flash_offset) == ("STM32 NUCLEO-F446RE", 0x08000000)
        assert generic.flash_offset is None
        esp.active = stm.active = True
        ports[:] = [usb("COM3", STLINK, 0x0483, 0x374B)]
        await agent.discover()
        assert len(agent.devices) == 3
        assert not esp.present and not esp.active
        assert not stm.active and stm.present and stm.port == stm.adapter.port == "COM3"
        assert not esp.descriptor()["online"]
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_ambiguous_serial_or_non_stlink_cannot_select_programmer(tmp_path, monkeypatch):
    ports = [usb("COM1", "SAME"), usb("COM2", "SAME"), usb("COM3", STLINK)]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(configured(tmp_path, "esp32=SAME", f"nucleo-f446re={STLINK}"))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        assert len(agent.inventory()) == 3
        assert all(not d["flash_supported"] for d in agent.inventory())
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_uno_profile_follows_registered_usb_bridge_and_excludes_other_boards(tmp_path, monkeypatch):
    ports = [usb("COM1", "UNO-123", 0x2341, 0x0043), usb("COM2", "MEGA-123", 0x2341, 0x0042)]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(configured(tmp_path, "uno-r3=UNO-123", "uno-r3=MEGA-123"))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        uno, other = agent.devices.values()
        assert (uno.board, uno.flash_offset, uno.descriptor()["flash_supported"]) == ("Arduino Uno R3", 0, True)
        assert other.flash_offset is None
        uno.active = True
        ports[:] = [usb("COM2", "UNO-123", 0x2341, 0x0043)]
        await agent.discover()
        assert agent.devices[uno.id].port == "COM2" and not uno.active
        assert not other.present
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_rotating_boards_after_full_inventory_preserves_recovery(tmp_path, monkeypatch):
    ports = [usb(f"COM{i}", f"board-{i}") for i in range(128)]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(configured(tmp_path, "esp32=NEW"))
    monkeypatch.setattr(agent, "_start_reader", lambda device: None)
    try:
        await agent.discover()
        recovering = next(iter(agent.devices.values()))
        recovering.quarantined = True
        ports[:] = [usb("COM1", "NEW")]
        await agent.discover()
        assert len(agent.devices) <= 128
        assert recovering.id in agent.devices and not recovering.present
        assert [d.board for d in agent.devices.values() if d.present] == ["ESP32"]
    finally:
        await agent.stop()
