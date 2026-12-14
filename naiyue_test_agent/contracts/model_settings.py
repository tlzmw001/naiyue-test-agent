"""Service commands for editing the local model file."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

PATH = '/api/v1/models/config'
COMMANDS = frozenset({PATH + '/save', PATH + '/test'})


class StrictInput(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', hide_input_in_errors=True)


class EntryEdit(StrictInput):
    op: Literal['create', 'update']
    id: str = Field(min_length=1)


class ProviderEdit(EntryEdit):
    family: Literal['openai', 'anthropic', 'ollama']
    base_url: str | None
    api_key: SecretStr | None = None


class ModelEdit(EntryEdit):
    entry: dict


class Change(StrictInput):
    provider: ProviderEdit | None = None
    model: ModelEdit | None = None
    make_default: bool = False


class SaveInput(StrictInput):
    request_id: str
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    change: Change

    @field_validator('request_id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value)) != value:
            raise ValueError('invalid_request_id')
        return value


class TestInput(SaveInput):
    test_model_id: str = Field(min_length=1)
