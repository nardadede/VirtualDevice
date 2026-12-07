"""Real HTTPS/WSS boundary tests with a private, test-only certificate authority."""
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import ssl

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import httpx
import pytest
from websockets.asyncio.client import connect

from test_network import Lab, receive_type, wait_until


def certificate(directory):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "VirtualDevice test only")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = directory / "test-ca.pem", directory / "test-key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    return cert_file, key_file


@pytest.mark.asyncio
async def test_production_login_secure_cookie_and_agent_work_over_verified_tls(tmp_path):
    lab = Lab(tmp_path)
    cert_file, key_file = certificate(tmp_path)
    context = ssl.create_default_context(cafile=str(cert_file))
    lab.url = f"https://127.0.0.1:{lab.port}"
    lab.ws = f"wss://127.0.0.1:{lab.port}"
    lab.environment.update(VD_ALLOWED_ORIGINS=lab.url, VD_SECURE_COOKIES="true", VD_DEMO="false",
                           SSL_CERT_FILE=str(cert_file))
    try:
        lab.server = lab.spawn("tls-server", [
            "-m", "uvicorn", "virtualdevice.server.app:app", "--host", "127.0.0.1",
            "--port", str(lab.port), "--ssl-certfile", str(cert_file), "--ssl-keyfile", str(key_file),
        ])
        wait_until(lambda: httpx.get(lab.url + "/api/health", verify=context).status_code == 200)
        with pytest.raises(httpx.ConnectError):
            httpx.get(lab.url + "/api/health", verify=ssl.create_default_context())
        lab.start_agent("lab-alpha")
        with httpx.Client(base_url=lab.url, verify=context, headers={"Origin": lab.url}) as client:
            assert client.post("/api/auth/demo", json={"role": "operator"}).status_code == 404
            login = client.post("/api/auth/login", json={
                "email": lab.environment["VD_ADMIN_EMAIL"], "password": lab.environment["VD_ADMIN_PASSWORD"],
            })
            assert login.status_code == 200, login.text
            cookie = login.headers["set-cookie"].lower()
            assert "; secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie
            devices = wait_until(lambda: client.get("/api/devices").json()["devices"])
            device = next(d for d in devices if d["flash_supported"])
            async with connect(lab.ws + "/ws/browser", ssl=context, origin=lab.url,
                               additional_headers={"Cookie": f'vd_session={client.cookies.get("vd_session")}'}) as ws:
                await receive_type(ws, "snapshot")
                await ws.send(json.dumps({"type": "subscribe", "device_id": device["id"], "after": 0}))
                record = await receive_type(ws, "serial")
                assert record["record"]["telemetry"]
                path = f'/api/devices/{device["id"]}'
                control = client.post(path + "/control")
                assert control.status_code == 200, control.text
                command = client.post(path + "/commands", json={
                    "epoch": control.json()["epoch"], "text": "ping", "line_ending": "lf",
                })
                assert command.status_code == 200 and command.json()["ok"], command.text
                assert client.post("/api/auth/logout").status_code == 200
                assert client.get("/api/devices").status_code == 401
    finally:
        lab.stop()
