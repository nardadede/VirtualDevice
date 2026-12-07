import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)


class Login(Model):
    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class AccountIdentity(Model):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=128)
    email: str = Field(min_length=1, max_length=254)

    @field_validator("name")
    @classmethod
    def display_name(cls, value):
        name = value.strip()
        if not name or not name.isprintable():
            raise ValueError("Geçerli bir ad soyad girin.")
        return name

    @field_validator("email")
    @classmethod
    def email_address(cls, value):
        email = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                            r"@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
                            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", email):
            raise ValueError("Geçerli bir e-posta adresi girin.")
        return email


class Registration(AccountIdentity):
    workspace_name: str = Field(min_length=1, max_length=128)
    workspace_code: str | None = None
    password: str = Field(min_length=8, max_length=1024)

    @field_validator("workspace_code")
    @classmethod
    def company_code(cls, value):
        if value is None:
            return None
        code = value.strip().lower()
        if len(code) > 63 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", code):
            raise ValueError("Şirket kodunda yalnızca a-z, 0-9 ve tek kısa çizgi kullanın.")
        return code

    @field_validator("workspace_name")
    @classmethod
    def company_name(cls, value):
        name = value.strip()
        if not name or not name.isprintable():
            raise ValueError("Geçerli bir şirket veya ekip adı girin.")
        return name


class DemoLogin(Model):
    role: Literal["operator", "viewer"]


class AgentPairing(Model):
    code: str = Field(pattern=r"^[A-Za-z0-9_-]{22}$")
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def computer_name(cls, value):
        name = value.strip()
        if not name or not name.isprintable():
            raise ValueError("Geçerli bir bilgisayar adı girin.")
        return name


class TunnelRequest(Model):
    duration_minutes: int = Field(ge=5)


class TunnelStart(Model):
    duration_minutes: int | None = Field(ge=5)
    share_panel: bool = False


class ExperimentNote(Model):
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("text")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("Gözlem notu boş olamaz.")
        return value.strip()


class Epoch(Model):
    epoch: int = Field(ge=1)


class Command(Epoch):
    text: str = Field(min_length=1, max_length=4096)
    line_ending: Literal["none", "lf", "crlf"] = "lf"

    @field_validator("text")
    @classmethod
    def byte_limit(cls, value):
        if len(value.encode()) > 4096:
            raise ValueError("Command exceeds 4 KiB")
        return value


class Descriptor(Model):
    id: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=128)
    port: str = Field(min_length=1, max_length=256)
    board: str = Field(min_length=1, max_length=128)
    online: bool
    simulated: bool
    baudrate: int = Field(ge=1, le=4000000)
    flash_supported: bool
    flash_offset: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    stream_id: str = Field(min_length=1, max_length=128)
    last_seq: int = Field(ge=0)
    serial_state: Literal[
        "ready", "opening", "not_present", "access_denied", "port_busy", "serial_error",
        "bootloader", "programming", "recovery_required",
    ] | None = None


class Record(Model):
    device_id: str = Field(min_length=1, max_length=160)
    stream_id: str = Field(min_length=1, max_length=128)
    seq: int = Field(ge=1)
    timestamp: str = Field(min_length=1, max_length=64)
    direction: Literal["rx", "tx", "system"]
    text: str = Field(max_length=16384)
    telemetry: dict[str, float | int] | None = None

    @field_validator("telemetry")
    @classmethod
    def bounded_metrics(cls, value):
        try:
            if value is not None and (
                len(value) > 32
                or any(len(k) > 64 or isinstance(v, bool) or not math.isfinite(v) for k, v in value.items())
            ):
                raise ValueError("Invalid telemetry")
        except OverflowError as exc:
            raise ValueError("Telemetry must be finite browser-representable numbers") from exc
        return value


class Recovery(Model):
    confirm_hardware_idle: Literal[True]
    confirm_minima_reset: bool = False
    confirm_micro_same_board: bool = False

    @field_validator("confirm_hardware_idle", mode="before")
    @classmethod
    def explicit_attestation(cls, value):
        if value is not True:
            raise ValueError("Explicit hardware-idle confirmation is required")
        return value


class FirmwareMetadata(Model):
    phase: Literal[
        "preparing", "backing_up", "writing", "verifying", "rolling_back", "completed", "recovery_required"
    ] | None = None
    integrity: Literal["pending", "verified", "failed"] | None = None
    rollback_status: Literal["none", "ready", "running", "succeeded", "failed", "unavailable"] | None = None
    backup_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator("phase", "integrity", "rollback_status", mode="before")
    @classmethod
    def supplied_state_cannot_be_null(cls, value):
        if value is None:
            raise ValueError("Supplied firmware state must not be null")
        return value
