"""Validate browser launches and hand them to an already open Windows Agent."""
from dataclasses import dataclass, field
import os
import re
from tempfile import NamedTemporaryFile
import time
from urllib.parse import parse_qs, urlsplit

from .pairing import _protect, site_address


SCHEME = "virtualdevice-agent"
_MAX_LINK_SIZE = 4096
_WORKSPACE_PATH = re.compile(r"/s/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


@dataclass(frozen=True)
class PairingLink:
    site: str
    code: str = field(repr=False)


def parse_pairing_link(value):
    try:
        if len(value) > _MAX_LINK_SIZE or "#" in value or any(not 32 < ord(char) < 127 for char in value):
            raise ValueError
        link = urlsplit(value)
        # Windows Shell may insert a slash after the protocol authority.
        if link.scheme != SCHEME or link.netloc != "pair" or link.path not in {"", "/"}:
            raise ValueError
        args = parse_qs(link.query, keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=2)
        if set(args) != {"site", "code"} or any(len(values) != 1 for values in args.values()):
            raise ValueError
        candidate = args["site"][0]
        if any(not 32 < ord(char) < 127 for char in candidate):
            raise ValueError
        site = site_address(candidate)
        url = urlsplit(site)
        # Match the exact panel path and authority we will show to the person approving the connection.
        host = url.hostname
        if ":" in host:
            if not re.fullmatch(r"[0-9a-f:.]+", host):
                raise ValueError
            host = f"[{host}]"
        elif len(host) > 253 or not all(_DOMAIN_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError
        authority = host if url.port is None else f"{host}:{url.port}"
        if url.netloc.lower() != authority or (url.path and not _WORKSPACE_PATH.fullmatch(url.path)):
            raise ValueError
        code = args["code"][0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{22}", code):
            raise ValueError
        return PairingLink(f"{url.scheme}://{authority}{url.path}", code)
    except ValueError:
        raise ValueError("Bağlantı isteği geçersiz. Panelde ‘Bu bilgisayarı bağla’ düğmesini yeniden kullan.") from None


def queue_pairing_link(directory, value):
    """Deliver an activation to the process that owns the desktop lock."""
    pending = directory / "activation.bin"
    encrypted = _protect(value.encode("ascii"))
    temporary = None
    try:
        with NamedTemporaryFile(dir=directory, prefix="activation-", suffix=".tmp", delete=False) as stream:
            temporary = pending.with_name(os.path.basename(stream.name))
            stream.write(encrypted)
        temporary.replace(pending)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def take_pairing_link(directory):
    pending = directory / "activation.bin"
    processing = directory / "activation.processing"
    try:
        pending.replace(processing)
    except FileNotFoundError:
        return None
    try:
        with processing.open("rb") as stream:
            if time.time() - os.fstat(stream.fileno()).st_mtime >= 300:
                return None
            encrypted = stream.read(_MAX_LINK_SIZE * 2 + 1)
        if len(encrypted) > _MAX_LINK_SIZE * 2:
            return None
        return parse_pairing_link(_protect(encrypted, decrypt=True).decode("ascii"))
    finally:
        processing.unlink(missing_ok=True)
