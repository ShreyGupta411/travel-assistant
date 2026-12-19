"""The request envelope: every agent call carries who it is for and who asked."""
from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel, Field


class Envelope(BaseModel):
    request_id: str = Field(default_factory=lambda: f"r-{uuid.uuid4().hex[:8]}")
    caller: str                         # module or agent making the call, checked against the registry
    users: list[str]                    # one user, or every member of a group trip
    session: Optional[str] = None
    purpose: str = "on_demand"          # on_demand | proactive_check | ingest
    budget_tokens: int = 0              # LLM token budget for this request (planner uses none yet)

    def as_caller(self, caller: str) -> "Envelope":
        """Same request, passed on by another agent."""
        return self.model_copy(update={"caller": caller})
