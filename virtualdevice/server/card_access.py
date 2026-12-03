from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CardGrant(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    device_id: str = Field(min_length=1, max_length=160)
    role: Literal["viewer", "operator"]


class CardAccessUpdate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    restricted: bool
    grants: list[CardGrant]
