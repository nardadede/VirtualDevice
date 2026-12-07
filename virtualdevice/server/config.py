import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    database_path: str = ".local/server.sqlite"
    agent_keys: dict[str, str] = field(default_factory=dict)
    demo_mode: bool = False
    secure_cookies: bool = False
    allowed_origins: list[str] = field(
        default_factory=lambda: ["http://127.0.0.1:8000", "http://localhost:8000"]
    )
    admin_email: str = "admin@virtualdevice.local"
    admin_password: str = ""
    platform_admin_email: str = ""
    platform_admin_hash: str = field(default="", repr=False)
    frontend_dir: str = "frontend/dist"
    lease_seconds: float = 30
    ack_timeout: float = 5
    heartbeat_timeout: float = 30
    session_seconds: float = 86400
    log_capacity: int = 2000
    browser_queue_size: int = 256
    agent_installer: str = "dist/windows/VirtualDevice-Agent-Setup.exe"
    cloudflared_executable: str | None = None

    def resolve_cloudflared(self) -> str | None:
        if self.demo_mode:
            return None
        if self.cloudflared_executable:
            candidate = Path(self.cloudflared_executable).expanduser()
        else:
            installed = shutil.which("cloudflared")
            if not installed and os.name != "nt":
                return None
            candidate = Path(installed or ".local/sunum-tools/cloudflared.exe")
        if candidate.is_file() and (os.name != "nt" or candidate.suffix.lower() == ".exe"):
            return str(candidate.resolve())
        return None

    @classmethod
    def from_env(cls):
        return cls(
            database_path=os.getenv("VD_DATABASE", ".local/server.sqlite"),
            agent_keys=json.loads(os.getenv("VD_AGENT_KEYS") or "{}"),
            demo_mode=os.getenv("VD_DEMO", "").lower() in {"1", "true", "yes"},
            secure_cookies=os.getenv("VD_SECURE_COOKIES", "").lower() in {"1", "true", "yes"},
            allowed_origins=[
                x.strip()
                for x in os.getenv("VD_ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(
                    ","
                )
                if x.strip()
            ],
            admin_email=os.getenv("VD_ADMIN_EMAIL", "admin@virtualdevice.local"),
            admin_password=os.getenv("VD_ADMIN_PASSWORD", ""),
            platform_admin_email=os.getenv("VD_PLATFORM_ADMIN_EMAIL", "").strip().lower(),
            platform_admin_hash=os.getenv("VD_PLATFORM_ADMIN_HASH", ""),
            frontend_dir=os.getenv("VD_FRONTEND_DIR", "frontend/dist"),
            agent_installer=os.getenv("VD_AGENT_INSTALLER", "dist/windows/VirtualDevice-Agent-Setup.exe"),
            cloudflared_executable=os.getenv("VD_CLOUDFLARED"),
        )
