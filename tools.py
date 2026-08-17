import ast
import json
import subprocess

from config import WORKDIR
from context import bound_tool_output
from hooks import current_agent_name
from memory_store import (
    MemoryResult,
    MemoryRuntime,
    MemoryStore,
    current_memory_runtime,
)
from skills import SKILL_LIST_MAX_LIMIT, list_skills, load_skill
from state import CURRENT_TODOS


def run_bash(command: str) -> str:
    """在 ``WORKDIR`` 中运行 Shell 命令，并返回截断后的合并输出。"""
    try:
        r = subprocess.run(command, shell=True, cwd=WORKDIR,
                           capture_output=True, text=True, timeout=120)
        out = (r.stdout + r.stderr).strip()
        return bound_tool_output(out, source="bash") if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Timeout (120s)"


def run_read(path: str, limit: int | None = None) -> str:
    """读取工作区相对路径的文本文件，可选地限制返回行数。"""
    try:
        file_path = (WORKDIR / path).resolve()
        lines = file_path.read_text().splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit} more lines)"]
        return bound_tool_output("\n".join(lines), source="read_file")
    except Exception as e:
        return f"Error: {e}"


def run_write(path: str, content: str) -> str:
    """向工作区相对路径写入文本，并在需要时创建父目录。"""
    try:
        file_path = (WORKDIR / path).resolve()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content)
        return f"Wrote {len(content)} bytes to {path}"
    except Exception as e:
        return f"Error: {e}"


def run_edit(path: str, old_text: str, new_text: str) -> str:
    """在工作区文件中替换 ``old_text`` 的第一个完全匹配项。"""
    try:
        file_path = (WORKDIR / path).resolve()
        text = file_path.read_text()
        if old_text not in text:
            return f"Error: text not found in {path}"
        file_path.write_text(text.replace(old_text, new_text, 1))
        return f"Edited {path}"
    except Exception as e:
        return f"Error: {e}"


def run_glob(pattern: str) -> str:
    """返回匹配给定 glob 模式且位于工作区内的路径。"""
    import glob as g
    try:
        results = []
        for match in g.glob(pattern, root_dir=WORKDIR):
            if (WORKDIR / match).resolve().is_relative_to(WORKDIR):
                results.append(match)
        return bound_tool_output("\n".join(results), source="glob") if results else "(no matches)"
    except Exception as e:
        return f"Error: {e}"


def _normalize_todos(todos):
    """解析并校验待办项，返回 ``(todos, error)``。"""
    if isinstance(todos, str):
        try:
            todos = json.loads(todos)
        except json.JSONDecodeError:
            try:
                todos = ast.literal_eval(todos)
            except (SyntaxError, ValueError):
                return None, "Error: todos must be a list or JSON array string"
    if not isinstance(todos, list):
        return None, "Error: todos must be a list"
    for i, t in enumerate(todos):
        if not isinstance(t, dict):
            return None, f"Error: todos[{i}] must be an object"
        if "content" not in t or "status" not in t:
            return None, f"Error: todos[{i}] missing 'content' or 'status'"
        if t["status"] not in ("pending", "in_progress", "completed"):
            return None, f"Error: todos[{i}] has invalid status '{t['status']}'"
    return todos, None


def run_todo_write(todos: list) -> str:
    """校验、替换并显示当前代理的待办列表。"""
    todos, error = _normalize_todos(todos)
    if error:
        return error
    CURRENT_TODOS[:] = todos
    lines = [f"\n\033[33m[{current_agent_name()}] ## Current Tasks\033[0m"]
    for t in CURRENT_TODOS:
        icon = {"pending": " ", "in_progress": "\033[36m>\033[0m", "completed": "\033[32mx\033[0m"}[t["status"]]
        lines.append(f"  [{icon}] {t['content']}")
    print("\n".join(lines))
    return f"Updated {len(CURRENT_TODOS)} tasks"


def run_subagent(
    task: str | None = None,
    mode: str = "single",
    tasks: list[dict[str, object]] | None = None,
) -> str:
    """在不导入主 CLI 模块的情况下执行受限子任务编排。

    导入被刻意延迟：``subagent.py`` 会复用本模块的工具注册表，
    在模块加载时导入会造成循环依赖。
    """
    from orchestration import run_subagent_request

    return run_subagent_request(task=task, mode=mode, tasks=tasks)


def run_list_skills(query: str = "", offset: int = 0, limit: int = 20) -> str:
    """搜索并分页返回可用技能元数据。"""
    return list_skills(query=query, offset=offset, limit=limit)


def run_load_skill(name: str, offset: int = 0) -> str:
    """加载并返回指定技能的完整说明。"""
    return load_skill(name, offset=offset)


def _memory_runtime_or_error() -> tuple[MemoryRuntime | None, str | None]:
    runtime = current_memory_runtime()
    if runtime is None:
        return None, MemoryStore.render_result(MemoryResult(
            error="Memory is unavailable outside a main-session turn",
        ))
    return runtime, None


def run_memory_propose(
    memory_type: str,
    content: str,
    tags: list[str] | None = None,
    expires_at: str | None = None,
    conflicts_with: list[str] | None = None,
) -> str:
    """提交待用户审核的跨会话记忆候选。"""
    runtime, error = _memory_runtime_or_error()
    if error:
        return error
    assert runtime is not None
    result = runtime.store.propose(
        memory_type,
        content,
        tags,
        actor=current_agent_name(),
        source_ref=runtime.source_ref,
        expires_at=expires_at,
        conflicts_with=conflicts_with,
    )
    return runtime.store.render_result(result)


def run_memory_search(
    query: str = "",
    tags: list[str] | None = None,
    status: str = "active",
    limit: int = 20,
) -> str:
    """检索经过审核的记忆以及显式请求的其他生命周期状态。"""
    runtime, error = _memory_runtime_or_error()
    if error:
        return error
    assert runtime is not None
    result = runtime.store.search(
        query,
        tags=tags,
        status=status,
        limit=limit,
    )
    return runtime.store.render_result(result)


TOOLS = [
    {"name": "bash", "description": "Run a shell command.",
     "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "read_file", "description": "Read file contents.",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}},
                      "required": ["path"]}},
    {"name": "write_file", "description": "Write content to a file.",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                      "required": ["path", "content"]}},
    {"name": "edit_file", "description": "Replace exact text in a file once.",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"},
                                                       "new_text": {"type": "string"}},
                      "required": ["path", "old_text", "new_text"]}},
    {"name": "glob", "description": "Find files matching a glob pattern.",
     "input_schema": {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]}},
    {"name": "todo_write", "description": "Create and manage a task list ...",
     "input_schema": {
         "type": "object",
         "properties": {
             "todos": {
                 "type": "array",
                 "items": {
                     "type": "object",
                     "properties": {
                         "content": {"type": "string"},
                         "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
                     },
                 },
             },
         },
         "required": ["todos"],
     },
     },
    {"name": "list_skills", "description": "Search and page through available skill metadata.",
     "input_schema": {
         "type": "object",
         "properties": {
             "query": {"type": "string", "description": "Optional name or description search."},
             "offset": {
                 "type": "integer",
                 "minimum": 0,
                 "description": "Zero-based result offset.",
             },
             "limit": {
                 "type": "integer",
                 "minimum": 1,
                 "maximum": SKILL_LIST_MAX_LIMIT,
                 "description": f"Page size from 1 to {SKILL_LIST_MAX_LIMIT}.",
             },
         },
     }},
    {"name": "load_skill", "description": "Load instructions for an available skill.",
     "input_schema": {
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
     }},
    {"name": "memory_propose",
     "description": "Propose a concise durable memory for explicit user review; this never approves it.",
     "input_schema": {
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
     }},
    {"name": "memory_search",
     "description": "Search bounded local cross-session memory by text, tags, type, and lifecycle status.",
     "input_schema": {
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
     }},
    {"name": "subagent", "description": "Delegate bounded read-only subtasks.",
     "input_schema": {
         "type": "object",
         "properties": {
             "task": {"type": "string", "description": "A self-contained task for the subagent."},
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
     }},
]

TOOL_HANDLERS = {
    "bash": run_bash, "read_file": run_read, "write_file": run_write,
    "edit_file": run_edit, "glob": run_glob, "todo_write": run_todo_write,
    "list_skills": run_list_skills, "load_skill": run_load_skill,
    "memory_propose": run_memory_propose, "memory_search": run_memory_search,
    "subagent": run_subagent,
}
