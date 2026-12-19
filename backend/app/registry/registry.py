"""Loads the agent and task registries and enforces who may call whom."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.config import REGISTRY_DIR
from app.core.envelope import Envelope


class RegistryError(PermissionError):
    pass


class Registry:
    def __init__(self, directory: Path = REGISTRY_DIR):
        self.agents: dict[str, dict[str, Any]] = yaml.safe_load(
            (directory / "agents.yaml").read_text())["agents"]
        self.tasks: dict[str, dict[str, Any]] = yaml.safe_load(
            (directory / "tasks.yaml").read_text())["tasks"]

    def check_agent_call(self, env: Envelope, agent: str) -> dict[str, Any]:
        """Raises unless env.caller is allowed to call `agent`. Returns the agent's entry."""
        entry = self.agents.get(agent)
        if entry is None:
            raise RegistryError(f"Unknown agent '{agent}'")
        if env.caller not in entry.get("allowed_callers", []):
            raise RegistryError(f"'{env.caller}' may not call '{agent}'")
        return entry

    def check_task_call(self, agent: str, task: str) -> dict[str, Any]:
        entry = self.tasks.get(task)
        if entry is None:
            raise RegistryError(f"Unknown task '{task}'")
        if agent not in entry.get("allowed_agents", []):
            raise RegistryError(f"Agent '{agent}' may not run task '{task}'")
        return entry

    def find_by_capability(self, capability: str) -> list[str]:
        return [name for name, e in self.agents.items() if capability in e.get("capabilities", [])]


@lru_cache
def get_registry() -> Registry:
    return Registry()
