from types import SimpleNamespace
import ctypes
import time

import pytest
import serial.tools

from virtualdevice.agent import diagnose
from virtualdevice.agent.adapters import SerialAdapter
from virtualdevice.agent.config import AgentConfig
from virtualdevice.agent.runtime import Agent
from virtualdevice.agent import micro_usb


def usb(path, product, location=None, serial=None, vid=0x2341):
    return SimpleNamespace(device=path, vid=vid, pid=product, location=location,
                           serial_number=serial, description="USB serial")


def settings(directory, *bindings, **kwargs):
    return AgentConfig("ws://localhost", "bench", "Bench", "secret", state_dir=directory, boards=bindings, **kwargs)


def test_windows_usb_socket_keeps_controller_but_ignores_cdc_interface():
    first = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)#USB(2)"
    other = first.replace("PCI(1400)", "PCI(1000)")
    location = micro_usb.windows_socket_key(first)
    assert location and micro_usb.windows_socket_key(first + "#USBMI(00)") == location
    assert micro_usb.windows_socket_key(other) != location
    assert micro_usb.windows_socket_key("USBROOT(0)") is None
    assert micro_usb.windows_socket_key("USBROOT(0)#USB(3)") is None


def test_windows_enumeration_binds_port_to_its_present_pnp_location(monkeypatch):
    path = "PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)"
    nodes = [
        ("USB\\VID_2341&PID_8037&MI_00\\7&A", "COM11", path + "#USBMI(0)"),
        ("USB\\VID_2341&PID_0037\\6&B", "COM7", path),
        ("USB\\VID_2341&PID_8037\\6&C", "COM12", "USBROOT(0)#USB(3)"),
        ("USB\\VID_2341&PID_0043\\UNO", "COM1", path),
    ]
    closed = []

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("node", ctypes.c_uint32)]

    def enumerate_node(devices, i, pointer):
        assert devices == 70 and pointer._obj.cbSize == ctypes.sizeof(Info)
        pointer._obj.node = i
        return i < len(nodes)

    def get_instance(devices, pointer, buffer, length, unused):
        buffer.value = nodes[pointer._obj.node][0]
        return True

    def get_name(key, field, reserved, value_type, buffer, size):
        assert field == "PortName"
        buffer._obj.value = nodes[key - 1][1]
        return 0

    def get_locations(devices, pointer, field, kind, buffer, size, used):
        assert field == 35
        buffer._obj.value = nodes[pointer._obj.node][2]
        return True

    api = SimpleNamespace(
        DIGCF_PRESENT=2, SPDRP_LOCATION_PATHS=35, DICS_FLAG_GLOBAL=1, DIREG_DEV=1,
        KEY_READ=0x20019, ULONG=ctypes.c_uint32, SP_DEVINFO_DATA=Info,
        SetupDiGetClassDevs=lambda guid, enum, hwnd, flags: 70 if enum == "USB" and flags == 6 else 0,
        SetupDiDestroyDeviceInfoList=closed.append, SetupDiEnumDeviceInfo=enumerate_node,
        SetupDiGetDeviceInstanceId=get_instance, SetupDiOpenDevRegKey=lambda devices, p, *unused: p._obj.node + 1,
        RegQueryValueEx=get_name, RegCloseKey=closed.append, SetupDiGetDeviceRegistryProperty=get_locations)
    monkeypatch.setattr(serial.tools, "list_ports_windows", api, raising=False)
    sockets = micro_usb.windows_micro_sockets()
    assert sockets == {("COM11", 0x2341, 0x8037): micro_usb.windows_socket_key(path),
                       ("COM7", 0x2341, 0x0037): micro_usb.windows_socket_key(path),
                       ("COM12", 0x2341, 0x8037): None}
    assert closed == [1, 2, 3, 70]


def test_local_diagnosis_reports_boot_mode_and_only_unique_micro_socket(monkeypatch, capsys):
    ports = [usb("COM8", 0x8037, "1-3.2:x.0"), usb("COM9", 0x0037, "1-2")]
    monkeypatch.setattr(diagnose, "discover_ports", lambda: ports)
    monkeypatch.setattr(diagnose.minima_dfu, "dfu_device_uids", lambda: [])
    assert diagnose.main([]) == 0
    output = capsys.readouterr().out
    assert "Arduino Micro" in output and "Caterina" in output
    assert "--board micro=location:1-3.2" in output
    ports.append(usb("COM7", 0x8037, "1-3.2:1.0"))
    diagnose.main([])
    assert "--board micro=location:1-3.2" not in capsys.readouterr().out


@pytest.mark.parametrize("binding", ["micro=COM3", "micro=location:", "micro=location:1-3:1.0", "micro=location:foo"])
def test_malformed_micro_binding_is_rejected(tmp_path, binding):
    with pytest.raises(ValueError):
        settings(tmp_path, binding)


async def test_bound_micro_follows_boot_port_without_opening_boot_terminal(tmp_path, monkeypatch):
    ports = [usb("COM3", 0x8037, "1-3.2:1.0")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(settings(tmp_path, "micro=location:1-3.2"))
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        board, = agent.devices.values()
        assert board.board == "Arduino Micro" and board.flash_offset == 0
        key = board.adapter.usb_key
        board.active = True
        ports[:] = [usb("COM9", 0x0037, "1-3.2"), usb("COM3", 0x8037, "1-4")]
        await agent.discover()
        assert board.present and not board.active
        assert board.adapter.usb_key == key and board.port == "COM9"
        assert board.descriptor()["port"] == "caterina://COM9"
        assert not board.descriptor()["online"]
        assert len(agent.devices) == 2
        other = next(d for d in agent.devices.values() if d is not board)
        assert other.flash_offset is None
        ports[:] = [usb("COM4", 0x8037, "1-3.2:x.0")]
        await agent.discover()
        assert board.present and board.port == "COM4" and board.descriptor()["port"] == "COM4"
    finally:
        await agent.stop()


async def test_same_com_mode_change_invalidates_control(tmp_path, monkeypatch):
    ports = [usb("COM3", 0x8037, "1-2")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(settings(tmp_path, "micro=location:1-2"))
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        board, = agent.devices.values()
        board.active = True
        ports[:] = [usb("COM3", 0x0037, "1-2")]
        await agent.discover()
        assert board.adapter.bootloader_only and not board.active
    finally:
        await agent.stop()


async def test_unbound_monitor_cannot_open_caterina_reusing_runtime_com(tmp_path, monkeypatch):
    ports = [usb("COM8", 0x8037, "1-2")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    monkeypatch.setattr("virtualdevice.agent.adapters.discover_ports", lambda: ports)
    agent = Agent(settings(tmp_path))
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        device, = agent.devices.values()
        assert device.adapter.observe_dtr and not device.descriptor()["flash_supported"]
        ports[:] = [usb("COM8", 0x0037, "1-2")]
        with pytest.raises(ValueError, match="USB mode"):
            device.adapter.check_usb_connection()
    finally:
        await agent.stop()


async def test_explicit_micro_rollback_requires_original_board_attestation(tmp_path, monkeypatch):
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: [usb("COM9", 0x0037, "1-2")])
    agent = Agent(settings(tmp_path, "micro=location:1-2"))
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        device, = agent.devices.values()
        agent.connected("connection")
        agent.journal.put("job", device.id, "unknown", 50, "Disconnected", phase="recovery_required",
                          backup_sha256="a" * 64, rollback_status="ready")
        request = dict(connection_id="connection", epoch=1, expires_at_ms=int(time.time() * 1000) + 10000,
                       confirm_hardware_idle=True, job_id="job")
        with pytest.raises(ValueError, match="original Arduino Micro"):
            agent._rollback_fence(request, device)
        agent._rollback_fence({**request, "confirm_micro_same_board": True}, device)
    finally:
        await agent.stop()


async def test_auto_micro_restores_original_device_identity_in_boot_mode_after_restart(tmp_path, monkeypatch):
    ports = [usb("COM3", 0x8037, "1-2")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    monkeypatch.setattr("virtualdevice.agent.runtime.minima_dfu.dfu_serials", set)
    config = settings(tmp_path, auto_boards=True)
    agent = Agent(config)
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        original, = agent.devices.values()
        agent.journal.put("job", original.id, "unknown", 50, "Disconnected", phase="recovery_required")
    finally:
        await agent.stop()

    ports[:] = [usb("COM7", 0x0037, "1-2"), usb("COM9", 0x0037, "1-5")]
    agent = Agent(config)
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        recovering, = agent.devices.values()
        assert recovering.id == original.id and recovering.quarantined
        assert recovering.descriptor()["port"] == "caterina://COM7"
    finally:
        await agent.stop()


def test_stale_legacy_flash_port_cannot_open_a_replacement_micro(monkeypatch):
    old = SerialAdapter("COM9", 115200, 0x10000)
    old.usb_product = (0x10C4, 0xEA60)
    monkeypatch.setattr("virtualdevice.agent.adapters.list_ports.comports",
                        lambda: [usb("COM9", 0x0037, "1-2")])
    with pytest.raises(ValueError, match="Arduino Micro"):
        old.check_usb_connection()


@pytest.mark.parametrize("bind,legacy", [((), "COM3"), (("esp32=SAME",), None), (("micro=location:1-2",), None)])
async def test_micro_never_inherits_esp32_or_ambiguous_programmer(tmp_path, monkeypatch, bind, legacy):
    ports = [usb("COM3", 0x8037, "1-2", "SAME"), usb("COM6", 0x0037, "1-2")]
    monkeypatch.setattr("virtualdevice.agent.runtime.discover_ports", lambda _: ports)
    agent = Agent(settings(tmp_path, *bind, flash_port=legacy))
    monkeypatch.setattr(agent, "_start_reader", lambda d: None)
    try:
        await agent.discover()
        assert all(d.flash_offset is None for d in agent.devices.values())
        assert all(d.port != "COM6" for d in agent.devices.values())
    finally:
        await agent.stop()
