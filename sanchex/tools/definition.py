from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any


ToolHandler = Callable[..., str]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler

    def public_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": deepcopy(self.input_schema),
        }


def build_registry(
    definitions: Iterable[ToolDefinition],
) -> tuple[list[dict[str, Any]], dict[str, ToolHandler]]:
    tools: list[dict[str, Any]] = []
    handlers: dict[str, ToolHandler] = {}
    for definition in definitions:
        if not definition.name or definition.name in handlers:
            raise ValueError("tool definitions must have unique non-empty names")
        tools.append(definition.public_schema())
        handlers[definition.name] = definition.handler
    return tools, handlers
