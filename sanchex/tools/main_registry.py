from collections.abc import Mapping

from .definition import ToolDefinition, ToolHandler, build_registry


def build_main_registry(
    handlers: Mapping[str, ToolHandler],
    *,
    skill_list_max_limit: int,
) -> tuple[list[dict], dict[str, ToolHandler]]:
    definitions = (
        ToolDefinition(
            "bash",
            "Run a shell command.",
            {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
            handlers["bash"],
        ),
        ToolDefinition(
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
            handlers["read_file"],
        ),
        ToolDefinition(
            "write_file",
            "Write content to a file.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
            handlers["write_file"],
        ),
        ToolDefinition(
            "edit_file",
            "Replace exact text in a file once.",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
                "required": ["path", "old_text", "new_text"],
            },
            handlers["edit_file"],
        ),
        ToolDefinition(
            "glob",
            "Find files matching a glob pattern.",
            {
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
            handlers["glob"],
        ),
        ToolDefinition(
            "todo_write",
            "Create and manage a task list ...",
            {
                "type": "object",
                "properties": {
                    "todos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": ["pending", "in_progress", "completed"],
                                },
                            },
                        },
                    },
                },
                "required": ["todos"],
            },
            handlers["todo_write"],
        ),
        ToolDefinition(
            "list_skills",
            "Search and page through available skill metadata.",
            {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Optional name or description search.",
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Zero-based result offset.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": skill_list_max_limit,
                        "description": f"Page size from 1 to {skill_list_max_limit}.",
                    },
                },
            },
            handlers["list_skills"],
        ),
        ToolDefinition(
            "load_skill",
            "Load instructions for an available skill.",
            {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Exact skill name from the system catalog.",
                    },
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Continuation offset for a large skill.",
                    },
                },
                "required": ["name"],
            },
            handlers["load_skill"],
        ),
        ToolDefinition(
            "memory_propose",
            "Propose a concise durable memory for explicit user review; this never approves it.",
            {
                "type": "object",
                "properties": {
                    "memory_type": {
                        "type": "string",
                        "enum": [
                            "user_preference",
                            "project_fact",
                            "technical_decision",
                            "workflow_rule",
                        ],
                    },
                    "content": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "expires_at": {
                        "type": "string",
                        "description": "Optional timezone-aware ISO-8601 expiry.",
                    },
                    "conflicts_with": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional active memory IDs this candidate conflicts with.",
                    },
                },
                "required": ["memory_type", "content", "tags"],
                "additionalProperties": False,
            },
            handlers["memory_propose"],
        ),
        ToolDefinition(
            "memory_search",
            "Search bounded local cross-session memory by text, tags, type, and lifecycle status.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "status": {
                        "type": "string",
                        "enum": ["active", "pending", "rejected", "archived", "all"],
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "additionalProperties": False,
            },
            handlers["memory_search"],
        ),
        ToolDefinition(
            "subagent",
            "Delegate bounded read-only subtasks.",
            {
                "type": "object",
                "properties": {
                    "task": {
                        "type": "string",
                        "description": "A self-contained task for the subagent.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["single", "parallel", "chain"],
                        "description": "How to schedule the supplied tasks.",
                    },
                    "tasks": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "task": {"type": "string"},
                                "kind": {
                                    "type": "string",
                                    "enum": [
                                        "research",
                                        "implementation_analysis",
                                        "code_review",
                                    ],
                                },
                            },
                            "required": ["id", "task", "kind"],
                            "additionalProperties": False,
                        },
                    },
                },
                "additionalProperties": False,
            },
            handlers["subagent"],
        ),
    )
    return build_registry(definitions)
