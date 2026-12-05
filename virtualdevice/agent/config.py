from dataclasses import dataclass, field
from pathlib import Path
import ipaddress
import re
from urllib.parse import urlsplit
from .micro_usb import USB_LOCATION


BOARD_SERIAL = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
MINIMA_UID = re.compile(r"[A-Fa-f0-9]{32}")


@dataclass
class AgentConfig:
    server: str
    agent_id: str
    name: str
    token: str = field(repr=False)
    simulate: bool = False
    state_dir: Path = Path(".local/agent")
    ports: tuple[str, ...] = ()
    baudrate: int = 115200
    flash_port: str | None = None
    flash_offset: int = 0x10000
    allow_insecure: bool = False
    buffer_capacity: int = 2000
    queue_capacity: int = 256
    boards: tuple[str, ...] = ()
    auto_boards: bool = False
    board_profiles: dict[str, str] = field(init=False, repr=False)

    def __post_init__(self):
        self.state_dir = Path(self.state_dir)
        if (self.boards or self.auto_boards) and self.flash_port:
            raise ValueError("Choose board profiles or the legacy fixed --flash-port")
        if self.auto_boards and self.baudrate == 1200:
            raise ValueError("1200 baud requests the bootloader on automatically detected Arduino boards")
        self.board_profiles = {}
        for binding in self.boards:
            profile, separator, serial = binding.partition("=")
            if (not separator or profile not in ("esp32", "nucleo-f446re", "uno-r3", "uno-r4-minima", "micro")
                    or not BOARD_SERIAL.fullmatch(serial)):
                raise ValueError("Expected --board PROFILE=USB_SERIAL or --board micro=location:USB_LOCATION")
            if profile == "micro":
                location = serial.removeprefix("location:")
                if not serial.startswith("location:") or len(location) > 100 or not USB_LOCATION.fullmatch(location):
                    raise ValueError("Arduino Micro requires --board micro=location:USB_LOCATION from local diagnosis")
                if self.baudrate == 1200:
                    raise ValueError("1200 baud requests the Arduino Micro bootloader")
            if profile == "uno-r4-minima":
                if not MINIMA_UID.fullmatch(serial):
                    raise ValueError("The UNO R4 Minima USB serial must contain the 32 hex digits of its MCU UID")
                if self.baudrate == 1200:
                    raise ValueError("1200 baud is a bootloader request on the UNO R4 Minima")
                serial = serial.upper()
            if serial in self.board_profiles or any(
                serial.upper() == previous.upper() and "uno-r4-minima" in (profile, previous_profile)
                for previous, previous_profile in self.board_profiles.items()
            ):
                raise ValueError("A USB serial number may have only one board profile")
            if profile == "nucleo-f446re" and not re.fullmatch(r"[A-Fa-f0-9]{24}", serial):
                raise ValueError("The NUCLEO-F446RE onboard ST-LINK USB serial must contain 24 hex digits")
            self.board_profiles[serial] = profile
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.agent_id):
            raise ValueError("Agent id must contain only letters, digits, underscore or hyphen")
        url = urlsplit(self.server)
        if url.scheme not in ("ws", "wss") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("Server must be a ws/wss URL without credentials, query or fragment")
        try:
            loopback = ipaddress.ip_address(url.hostname).is_loopback
        except ValueError:
            loopback = url.hostname.lower() == "localhost"
        if url.scheme == "ws" and not loopback and not self.allow_insecure:
            raise ValueError("Remote Agents require wss://; explicit --allow-insecure is for development only")
        if not self.token or len(self.token) > 4096 or "\n" in self.token or "\r" in self.token:
            raise ValueError("Agent token is missing or invalid")
        if not 1 <= self.baudrate <= 4_000_000 or not 0 <= self.flash_offset <= 0xFFFFFFFF:
            raise ValueError("Invalid baud rate or flash offset")
        if not 1 <= self.buffer_capacity <= 10000 or not 1 <= self.queue_capacity <= 4096:
            raise ValueError("Invalid buffer/queue capacity")
        if not self.name or len(self.name) > 120:
            raise ValueError("Agent name must be 1-120 characters")

    @property
    def websocket_url(self):
        return self.server.rstrip("/") + "/ws/agent/" + self.agent_id
