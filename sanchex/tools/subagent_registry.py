from typing import Iterable

from ..skills.catalog import SKILL_LIST_MAX_LIMIT
from .filesystem import run_glob, run_read
from .shell import run_bash
from .skill_tools import run_load_skill
from .definition import ToolDefinition, ToolHandler, build_registry


DEFAULT_SUBAGENT_TOOL_NAMES = frozenset({"read_file", "glob", "load_skill"})
TRUSTED_SUBAGENT_TOOL_NAMES = DEFAULT_SUBAGENT_TOOL_NAMES | {"bash"}
FORBIDDEN_SUBAGENT_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "todo_write",
    "subagent",
    "memory_propose",
    "memory_search",
})

_DEFINITIONS = {
    "bash": ToolDefinition(
        "bash",
        "Run a shell command.",
        {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
        run_bash,
    ),
    "read_file": ToolDefinition(
        "read_file",
        "Read file contents.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "limit": {"type": "integer"},
            },
            "required": ["path"],
        },
        run_read,
    ),
    "glob": ToolDefinition(
        "glob",
        "Find files matching a glob pattern.",
        {
            "type": "object",
            "properties": {"pattern": {"type": "string"}},
            "required": ["pattern"],
        },
        run_glob,
    ),
    "load_skill": ToolDefinition(
        "load_skill",
        "Load instructions for an available skill.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Exact skill name from the system catalog."},
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Continuation offset for a large skill.",
                },
            },
            "required": ["name"],
        },
        run_load_skill,
    ),
}


def build_subagent_registries(
    allowed_tools: Iterable[str],
) -> tuple[list[dict], dict[str, ToolHandler]]:
    """Build aligned leaf registries from an explicit safe catalog."""
    if isinstance(allowed_tools, str):
        raise ValueError("allowed_tools must be a collection of tool names")
    try:
        allowed = frozenset(allowed_tools)
    except TypeError as exc:
        raise ValueError("allowed_tools must be a collection of tool names") from exc
    if any(not isinstance(name, str) or not name for name in allowed):
        raise ValueError("allowed_tools must contain non-empty strings")
    invalid = allowed - TRUSTED_SUBAGENT_TOOL_NAMES
    forbidden = allowed & FORBIDDEN_SUBAGENT_TOOL_NAMES
    if invalid or forbidden:
        names = sorted(invalid | forbidden)
        raise ValueError(f"tools are not allowed for subagents: {', '.join(names)}")

    unknown = allowed - set(_DEFINITIONS)
    if unknown:
        raise ValueError(f"unknown subagent tools: {', '.join(sorted(unknown))}")

    ordered_names = [name for name in _DEFINITIONS if name in allowed]
    return build_registry(_DEFINITIONS[name] for name in ordered_names)


SUBAGENT_TOOLS, SUBAGENT_HANDLERS = build_subagent_registries(
    DEFAULT_SUBAGENT_TOOL_NAMES
)
