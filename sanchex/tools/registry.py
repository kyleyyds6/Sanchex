import ast
import json

from ..config import WORKDIR
from ..hooks.runtime import current_agent_name
from ..memory.store import (
    MemoryResult,
    MemoryRuntime,
    MemoryStore,
    current_memory_runtime,
)
from ..skills.catalog import SKILL_LIST_MAX_LIMIT, list_skills, load_skill
from ..orchestration import runtime as orchestration_runtime
from . import filesystem as _filesystem
from . import shell as _shell
from .main_registry import build_main_registry
from .state import CURRENT_TODOS

subprocess = _shell.subprocess


def run_bash(command: str) -> str:
    """在 ``WORKDIR`` 中运行 Shell 命令，并返回截断后的合并输出。"""
    return _shell.run_bash(command, workdir=WORKDIR)


def run_read(path: str, limit: int | None = None) -> str:
    """读取工作区相对路径的文本文件，可选地限制返回行数。"""
    return _filesystem.run_read(path, limit, workdir=WORKDIR)


def run_write(path: str, content: str) -> str:
    """向工作区相对路径写入文本，并在需要时创建父目录。"""
    return _filesystem.run_write(path, content, workdir=WORKDIR)


def run_edit(path: str, old_text: str, new_text: str) -> str:
    """在工作区文件中替换 ``old_text`` 的第一个完全匹配项。"""
    return _filesystem.run_edit(path, old_text, new_text, workdir=WORKDIR)


def run_glob(pattern: str) -> str:
    """返回匹配给定 glob 模式且位于工作区内的路径。"""
    return _filesystem.run_glob(pattern, workdir=WORKDIR)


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
    """Execute bounded subtask orchestration through the injected package seam."""
    return orchestration_runtime.run_subagent_request(
        task=task,
        mode=mode,
        tasks=tasks,
    )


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


TOOLS, TOOL_HANDLERS = build_main_registry({
    "bash": run_bash, "read_file": run_read, "write_file": run_write,
    "edit_file": run_edit, "glob": run_glob, "todo_write": run_todo_write,
    "list_skills": run_list_skills, "load_skill": run_load_skill,
    "memory_propose": run_memory_propose, "memory_search": run_memory_search,
    "subagent": run_subagent,
}, skill_list_max_limit=SKILL_LIST_MAX_LIMIT)
