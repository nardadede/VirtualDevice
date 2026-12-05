from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from http.client import IncompleteRead
import socket
import ssl
from threading import Thread
from urllib.error import URLError

import pytest

from virtualdevice.agent.pairing import Connection, load_connection, pair, save_connection, site_address
from virtualdevice.agent import pairing


@contextmanager
def loopback_server(reply):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, json.loads(body), self.headers.get("Authorization")))
            status, headers, payload = reply
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("address", [
    "http://example.com", "http://127.0.0.1.example.com", "ftp://example.org",
    "https://user@site.example", "https://site.example?code=value",
    "https://site.example:99999", "https://site.example#fragment", "https://site.example\\other",
])
def test_pairing_accepts_tls_or_exact_loopback(address):
    with pytest.raises(ValueError):
        site_address(address)


def test_pairing_uses_existing_agent_configuration_and_trimmed_inputs(tmp_path):
    credentials = {"agent_id": "paired-PC-1", "token": "x" * 43}
    with loopback_server((201, {}, json.dumps(credentials).encode())) as (url, received):
        connection = pair(" " + url + "/ ", " abcdefghijklmnopqrstuv ", " Test PC ")
    assert received == [("/api/agent-pairings/redeem", {"code": "abcdefghijklmnopqrstuv", "name": "Test PC"}, None)]
    config = connection.agent_config(tmp_path)
    assert config.websocket_url == url.replace("http:", "ws:") + "/ws/agent/paired-PC-1"
    assert config.state_dir == tmp_path / "agents" / "paired-PC-1"
    assert config.auto_boards and config.token == credentials["token"]
    assert credentials["token"] not in repr(connection)


def test_pairing_never_redirects_a_code_to_another_server():
    code = "abcdefghijklmnopqrstuv"
    with loopback_server((201, {}, b"{}")) as (destination, forwarded):
        with loopback_server((307, {"Location": destination}, b"")) as (origin, received):
            with pytest.raises(ValueError):
                pair(origin, code, "Test PC")
    assert len(received) == 1 and not forwarded


@pytest.mark.parametrize("error, message", [
    (URLError(socket.gaierror("private-address")), "DNS"),
    (URLError(ssl.SSLError("private-address")), "HTTPS"),
    (IncompleteRead(b"private-address"), "bağlantı kesildi"),
    (ConnectionResetError("private-address"), "bağlantı kesildi"),
])
def test_pairing_reports_network_stage_without_disclosing_response(monkeypatch, error, message):
    class BrokenConnection:
        def open(self, *_args, **_kwargs):
            raise error
    monkeypatch.setattr(pairing, "build_opener", lambda *_args: BrokenConnection())
    with pytest.raises(ValueError, match=message) as result:
        pair("https://lab.example", "abcdefghijklmnopqrstuv", "Test PC")
    assert "private-address" not in str(result.value)


def test_malformed_saved_site_fails_before_credentials_are_opened(tmp_path):
    path = tmp_path / "connection.json"
    path.write_text(json.dumps({"site": None, "name": "Old PC", "agent_id": "old", "credential": "wrong"}))
    with pytest.raises(ValueError):
        load_connection(path)


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_saved_connection_uses_windows_encryption(tmp_path):
    token = "secret" * 7
    connection = Connection("https://lab.example", "paired-PC-1", "Test PC", token)
    path = tmp_path / "connection.json"
    save_connection(path, connection)
    assert token.encode() not in path.read_bytes()
    assert load_connection(path) == connection
