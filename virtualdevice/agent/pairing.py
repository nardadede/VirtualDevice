"""Pair a desktop Agent and keep its credentials in the Windows user profile."""
import base64
import ctypes
from dataclasses import dataclass, field
from http.client import HTTPException
import ipaddress
import json
import re
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .config import AgentConfig
from .firmware import durable_write


def site_address(value):
    address = value.strip().rstrip("/")
    if len(address) > 2048 or "\\" in address or any(c.isspace() or not c.isprintable() for c in address):
        raise ValueError("Geçerli bir VirtualDevice site adresi gir.")
    try:
        url = urlsplit(address)
        port = url.port
        if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
                or url.query or url.fragment or "?" in address or "#" in address or port == 0):
            raise ValueError
    except ValueError:
        raise ValueError("Geçerli bir VirtualDevice site adresi gir.") from None
    try:
        loopback = ipaddress.ip_address(url.hostname).is_loopback
    except ValueError:
        loopback = url.hostname == "localhost"
    if url.scheme == "http" and not loopback:
        raise ValueError("Ortak VirtualDevice sitesine HTTPS adresiyle bağlan.")
    return address


@dataclass(frozen=True)
class Connection:
    site: str
    agent_id: str
    name: str
    token: str = field(repr=False)

    def agent_config(self, directory):
        site = site_address(self.site)
        return AgentConfig(server="ws" + site[4:], agent_id=self.agent_id, name=self.name,
                           token=self.token, state_dir=directory / "agents" / self.agent_id,
                           auto_boards=True)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def pair(site, code, name):
    site, code, name = site_address(site), code.strip(), name.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{22}", code):
        raise ValueError("Panelde oluşturulan bağlantı kodunu gir.")
    if not name or len(name) > 120 or not name.isprintable():
        raise ValueError("Bilgisayar adı 1 ile 120 karakter arasında olmalı.")
    request = Request(site + "/api/agent-pairings/redeem", method="POST",
                      headers={"Content-Type": "application/json", "Accept": "application/json"},
                      data=json.dumps({"code": code, "name": name}).encode())
    # Verify HTTPS with the OS trust store. Never forward a one-time code on redirects.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=8) as response:
            content = response.read(8193)
            if response.status != 201 or len(content) > 8192:
                raise ValueError
            credentials = json.loads(content)
        agent_id, token = credentials["agent_id"], credentials["token"]
        if not (re.fullmatch(r"[A-Za-z0-9_-]{1,64}", agent_id) and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token)):
            raise ValueError
    except HTTPError as error:
        messages = {
            400: "Kod geçersiz, süresi dolmuş veya kullanılmış. Panelden yeni kod al.",
            403: "Site bu bağlantıda eşleştirmeye izin vermiyor.",
            429: "Çok fazla deneme yapıldı. Biraz bekleyip tekrar dene.",
        }
        error.close()
        raise ValueError(messages.get(error.code, f"Eşleştirme başarısız (HTTP {error.code}). Panelin veya geçici Agent tünelinin adresini kontrol et.")) from None
    except URLError as error:
        if isinstance(error.reason, socket.gaierror):
            raise ValueError("Panel adresi DNS ile bulunamadı. Adresi ve varsa geçici tünelin açık olduğunu kontrol et.") from None
        if isinstance(error.reason, ssl.SSLError):
            raise ValueError("Panelin HTTPS bağlantısı doğrulanamadı. Adresi ve bilgisayarın tarihini kontrol et.") from None
        raise ValueError("Siteye ulaşılamadı. Adresi ve internet bağlantını kontrol et.") from None
    except (HTTPException, ConnectionError):
        raise ValueError("Eşleştirme yanıtı alınmadan bağlantı kesildi. Kod kullanılmış görünürse panelden yeni kod al.") from None
    except OSError:
        raise ValueError("Siteye ulaşılamadı. Adresi ve internet bağlantını kontrol et.") from None
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Sunucudan geçerli bir eşleştirme yanıtı alınamadı.") from None
    return Connection(site, agent_id, name, token)


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _protect(data, decrypt=False):
    source = ctypes.create_string_buffer(data)
    source_blob = _DataBlob(len(data), ctypes.addressof(source))
    output = _DataBlob()
    crypto = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    operation.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob)]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not operation(ctypes.byref(source_blob), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


def save_connection(path, connection):
    encrypted = base64.b64encode(_protect(connection.token.encode())).decode("ascii")
    durable_write(path, json.dumps({"site": connection.site, "agent_id": connection.agent_id,
                                    "name": connection.name, "credential": encrypted}).encode())


def load_connection(path):
    with path.open("rb") as stream:
        value = json.loads(stream.read(8193))
    if not isinstance(value, dict) or not all(isinstance(value.get(key), str) for key in ("site", "name", "agent_id", "credential")):
        raise ValueError("Kayıtlı eşleştirme bilgileri geçersiz.")
    site = site_address(value["site"])
    token = _protect(base64.b64decode(value["credential"], validate=True), decrypt=True).decode()
    return Connection(site, value["agent_id"], value["name"], token)
