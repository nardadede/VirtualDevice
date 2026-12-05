from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest

from virtualdevice.agent import diagnose


UID = "0123456789ABCDEF0123456789ABCDEF"


def port(device, vid=None, pid=None, serial=None, description="USB serial"):
    return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial, description=description)


def hardware(monkeypatch, ports, bootloaders=()):
    monkeypatch.setattr(diagnose, "discover_ports", lambda: ports)
    monkeypatch.setattr(diagnose.minima_dfu, "dfu_device_uids", lambda: list(bootloaders))


def test_lists_local_minima_and_distinguishes_generic_usb_bridge(monkeypatch, capsys):
    hardware(monkeypatch, [port("COM5", 0x2341, 0x0069, UID.lower()), port("COM8", 0x10C4, 0xEA60, "bridge")])
    assert diagnose.main([]) == 0
    out = capsys.readouterr().out
    assert "COM5" in out and "2341:0069" in out and "--board uno-r4-minima=" + UID in out
    assert "COM8" in out and "10C4:EA60" in out and "bridge" in out
    assert "--board esp32=" not in out


def test_duplicate_identity_and_unreadable_dfu_never_recommend_an_ambiguous_binding(monkeypatch, capsys):
    hardware(monkeypatch, [port("COM3", 0x2341, 0x0069, UID), port("COM6", 0x2341, 0x0069, UID)], [None])
    assert diagnose.main([]) == 0
    out = capsys.readouterr().out
    assert "DFU" in out and "seri numarası okunamadı" in out
    assert "birden fazla" in out and "--board" not in out


def test_dfu_without_a_com_port_is_identified(monkeypatch, capsys):
    hardware(monkeypatch, [], [UID])
    assert diagnose.main([]) == 0
    out = capsys.readouterr().out
    assert "DFU" in out and UID in out and "seri terminal" in out


def test_reports_dfu_bootloaders_even_if_the_identity_cannot_select_a_unique_board(monkeypatch):
    class Unreadable:
        @property
        def serial_number(self):
            raise ValueError("USB string descriptor unavailable")

    def devices(pid):
        assert pid == diagnose.minima_dfu.BOOTLOADER
        return [SimpleNamespace(serial_number=UID), Unreadable(), SimpleNamespace(serial_number=UID)]

    monkeypatch.setattr(diagnose.minima_dfu, "_devices", devices)
    assert diagnose.minima_dfu.dfu_device_uids() == [UID, None, UID]


def test_uses_family_specific_usb_evidence_and_identifies_only_the_debugger_on_stlink(monkeypatch, capsys):
    hardware(monkeypatch, [port("COM3", 0x2341, 0x0043, "UNO-123"), port("COM5", 0x0483, 0x374B, "LINK")])
    assert diagnose.main([]) == 0
    out = capsys.readouterr().out
    assert "--board uno-r3=UNO-123" in out
    assert "ST-LINK bağlantısı" in out and "kart üzerindeki modeli kontrol edin" in out
    assert "--board nucleo-f446re=LINK" not in out


def test_no_devices_gives_actionable_local_result(monkeypatch, capsys):
    hardware(monkeypatch, [])
    assert diagnose.main([]) == 1
    assert "veri kablosu" in capsys.readouterr().out


def test_desktop_report_shows_ports_profiles_and_dfu_without_cli_instructions(monkeypatch, capsys):
    hardware(monkeypatch, [port("COM5", 0x2341, 0x0069, UID), port("COM8", 0x2341, 0x0043, "UNO-123")])
    lines = []
    assert diagnose.show_usb(emit=lines.append, cli_hints=False)
    report = "\n".join(lines)
    assert "COM5" in report and "R4 Minima" in report and "COM8" in report
    assert "--board" not in report and "kimliğini kontrol edin" not in report
    assert not capsys.readouterr().out
    hardware(monkeypatch, [], [UID])
    lines.clear()
    assert diagnose.show_usb(emit=lines.append, cli_hints=False)
    assert "DFU" in "\n".join(lines)


@contextmanager
def health_server(body):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.headers.get("Authorization")))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            yield "ws://127.0.0.1:" + str(server.server_port), requests
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("body,expected,result", [
    (b'{"status":"ok","version":"0.1.0"}', "sunucusuna erişildi", 0),
    (b'<html>Login</html>', "sağlık yanıtı alınamadı", 1),
])
def test_optional_health_call_checks_application_response_and_preserves_base_path(monkeypatch, capsys, body, expected, result):
    hardware(monkeypatch, [port("COM3")])
    monkeypatch.setenv("VD_AGENT_TOKEN", "must-not-be-sent")
    with health_server(body) as (url, requests):
        assert diagnose.main(["--server", url + "/lab/"]) == result
    assert requests == [("/lab/api/health", None)]
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize("address", [
    "wss://name:PRIVATE@localhost", "wss://localhost/?token=PRIVATE", "wss://localhost:PRIVATE",
    "http://PRIVATE\x00host/",
])
def test_malformed_urls_never_echo_credentials(monkeypatch, capsys, address):
    hardware(monkeypatch, [])
    assert diagnose.main(["--server", address]) != 0
    out = capsys.readouterr()
    assert "Sunucu adresi" in out.out and "PRIVATE" not in out.out + out.err
