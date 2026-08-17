from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ...context.conversation import ConversationContext
from .loop import AgentRunState, agent_loop


@dataclass(frozen=True)
class MainTurn:
    messages: list[dict[str, Any]]
    agent_name: str = "main"
    max_tokens: int = 8000
    max_iterations: int = 20
    audit_log: list[dict[str, Any]] | None = None
    context: ConversationContext | None = None
    deadline: float | None = None
    run_state: AgentRunState | None = None


class MainAgent:
    """Configured main-agent runtime with one turn-level interface."""

    def __init__(
        self,
        *,
        tools: list[dict[str, Any]],
        handlers: Mapping[str, Callable[..., str]],
        system: str | None = None,
        model: str | None = None,
        loop: Callable[..., list[dict[str, Any]]] = agent_loop,
    ) -> None:
        self._tools = tools
        self._handlers = handlers
        self._system = system
        self._model = model
        self._loop = loop

    def run(self, turn: MainTurn) -> list[dict[str, Any]]:
        return self._loop(
            turn.messages,
            tools=self._tools,
            handlers=self._handlers,
            system=self._system,
            model=self._model,
            max_tokens=turn.max_tokens,
            agent_name=turn.agent_name,
            max_iterations=turn.max_iterations,
            audit_log=turn.audit_log,
            context=turn.context,
            deadline=turn.deadline,
            run_state=turn.run_state,
        )
