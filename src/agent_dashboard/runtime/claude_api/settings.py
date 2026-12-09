"""The dashboard's Claude API key form. Terok's vault owns the credential."""

import re

from pydantic import BaseModel, Field

from agent_dashboard.domain.base import DomainModel

KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,300}$")


class ClaudeApiStatus(DomainModel):
    # None means the vault cannot currently be read.
    key_set: bool | None


class ClaudeApiUpdate(BaseModel):
    # An empty string removes the credential.
    api_key: str = Field(max_length=400)
