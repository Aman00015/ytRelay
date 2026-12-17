from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Platform = Literal["discord", "telegram"]
Node = Literal["youtube", "websub", "filter", "formatter", "discord", "telegram"]
Template = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Position(BaseModel):
    x: float = Field(ge=-25000, le=25000)
    y: float = Field(ge=-25000, le=25000)


class DestinationInput(BaseModel):
    enabled: bool = True
    clear: bool = False
    webhook_url: str | None = Field(None, max_length=250)
    bot_token: str | None = Field(None, max_length=150)
    chat_id: str | None = Field(None, max_length=80)


class WorkflowInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    channel_id: str | None = Field(None, max_length=24)
    template: Template
    layout: dict[Node, Position] = Field(default_factory=dict)
    destinations: dict[Platform, DestinationInput] = Field(default_factory=dict)


class ResolveInput(BaseModel):
    value: str = Field(min_length=1, max_length=300)


class PreferenceInput(BaseModel):
    poll_interval_minutes: int = Field(ge=1, le=1440)
    default_template: Template
