from pydantic import BaseModel, ConfigDict, Field, model_validator

from virtualdevice.heartbeat import (
    MAX_HEARTBEAT_INTERVAL,
    MAX_HEARTBEAT_TIMEOUT,
    MIN_HEARTBEAT_INTERVAL,
    MIN_HEARTBEAT_TIMEOUT,
    MIN_HEARTBEAT_TIMEOUT_MULTIPLE,
)


class HeartbeatSettings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    interval_seconds: int = Field(ge=MIN_HEARTBEAT_INTERVAL, le=MAX_HEARTBEAT_INTERVAL)
    timeout_seconds: int = Field(ge=MIN_HEARTBEAT_TIMEOUT, le=MAX_HEARTBEAT_TIMEOUT)

    @model_validator(mode="after")
    def timeout_covers_missed_heartbeats(self):
        if self.timeout_seconds < MIN_HEARTBEAT_TIMEOUT_MULTIPLE * self.interval_seconds:
            raise ValueError("Heartbeat timeout must be at least three times the interval")
        return self
