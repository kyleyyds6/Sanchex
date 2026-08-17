#!/usr/bin/env python3

import os
import shlex
import uuid

import config

try:
    import readline
    readline.parse_and_bind('set bind-tty-special-chars off')
    readline.parse_and_bind('set input-meta on')
    readline.parse_and_bind('set output-meta on')
    readline.parse_and_bind('set convert-meta off')
except ImportError:
    pass

from agent import agent_loop, latest_response_text
from context import MEMORY_CONTEXT_MARKER, ConversationContext
from hooks import trigger_hooks
from mcp_runtime import MCPRuntime
from memory_store import MemoryResult, MemoryStore, memory_runtime
from session_store import SessionData, SessionStore
from tools import TOOLS, TOOL_HANDLERS


MEMORY_USAGE = """Memory commands:
  /memory pending [--tag TAG ...]
  /memory search QUERY [--tag TAG ...] [--status active|pending|rejected|archived|all]
  /memory approve ID [--supersede ID ...]
  /memory reject ID [--reason TEXT]
  /memory archive ID [--reason TEXT]"""


def _print_latest_response(messages: list[dict]) -> None:
    """打印最终助手文本或循环终止提示。"""
    text = latest_response_text(messages)
    if text:
        print(text)


def _session_id() -> str:
    """读取显式 session ID；未设置时创建一次性会话。"""
    configured = os.getenv("SANCHEX_SESSION_ID", "").strip()
    return configured or f"main-{uuid.uuid4().hex}"


def _session_store() -> SessionStore:
    """构造 Sanchex 当前配置对应的会话存储。"""
    return SessionStore(config.sanchex_home() / "runtime" / "sessions")


def _memory_store() -> MemoryStore:
    """Construct the shared local memory store for all CLI sessions."""
    return MemoryStore(config.sanchex_home() / "runtime" / "memory")


def _legacy_session_store() -> SessionStore:
    """构造迁移期只读的旧 Trellis 会话存储。"""
    return SessionStore(config.WORKDIR / ".trellis" / ".runtime" / "sessions")


def _load_session(
    store: SessionStore,
    session_id: str,
) -> tuple[SessionData, str | None]:
    """优先读取新目录；仅在新档不存在时兼容读取旧目录。"""
    data, diagnostic = store.load(session_id)
    new_path = store.path_for(session_id)
    if diagnostic or new_path.exists():
        return data, diagnostic

    legacy_store = _legacy_session_store()
    if legacy_store.root == store.root:
        return data, diagnostic
    if not legacy_store.path_for(session_id).is_file():
        return data, diagnostic
    return legacy_store.load(session_id)


def _open_session() -> tuple[SessionStore, str, ConversationContext]:
    """加载会话摘要并构造 CLI 使用的上下文对象。"""
    session_id = _session_id()
    store = _session_store()
    data, diagnostic = _load_session(store, session_id)
    if diagnostic:
        print(f"\033[33m[session] {diagnostic}\033[0m")
    print(f"\033[90m[session] {store.session_key(session_id)}\033[0m")
    context = ConversationContext(
        summary=data.summary,
        file_events=data.file_events,
        workdir=config.WORKDIR,
    )
    return store, session_id, context


def _save_session(
    store: SessionStore,
    session_id: str,
    context: ConversationContext,
) -> None:
    """保存摘要和文件事件，存档失败不阻塞当前 CLI。"""
    summary, file_events = context.export_state()
    diagnostic = store.save(SessionData(
        session_id=session_id,
        summary=summary,
        file_events=file_events,
    ))
    if diagnostic:
        print(f"\033[33m[session] {diagnostic}\033[0m")


def _load_mcp_runtime() -> MCPRuntime | None:
    """加载可选 MCP 扩展；扩展故障不阻塞内置 CLI。"""
    try:
        runtime = MCPRuntime.load(
            base_tools=TOOLS,
            base_handlers=TOOL_HANDLERS,
            config_path=config.mcp_config_path(),
            workdir=config.WORKDIR,
        )
    except Exception:
        print("\033[33m[mcp] MCP runtime could not initialize; MCP is disabled\033[0m")
        return None
    for diagnostic in runtime.diagnostics:
        print(f"\033[33m[mcp] {diagnostic}\033[0m")
    return runtime


def _print_memory_diagnostics(result: MemoryResult) -> None:
    """Print store health without dumping memory records during maintenance."""
    if result.error:
        print(f"\033[33m[memory] {MemoryStore.render_result(MemoryResult(error=result.error))}\033[0m")
    if result.diagnostics:
        diagnostic = MemoryStore.render_result(MemoryResult(
            diagnostics=result.diagnostics,
        ))
        print(f"\033[33m[memory] {diagnostic}\033[0m")


def _open_memory_store() -> MemoryStore:
    """Open the event store and repair its generated Markdown projection."""
    store = _memory_store()
    _print_memory_diagnostics(store.sync_markdown())
    return store


def _memory_usage(error: str | None = None) -> str:
    return f"Error: {error}\n{MEMORY_USAGE}" if error else MEMORY_USAGE


def _parse_tags_and_status(
    arguments: list[str],
    *,
    allow_status: bool = True,
) -> tuple[str, list[str], str] | None:
    query: list[str] = []
    tags: list[str] = []
    status = "active"
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in {"--tag", "--status"}:
            if token == "--status" and not allow_status:
                return None
            if index + 1 >= len(arguments) or arguments[index + 1].startswith("--"):
                return None
            value = arguments[index + 1]
            if token == "--tag":
                tags.append(value)
            else:
                status = value
            index += 2
            continue
        if token.startswith("--"):
            return None
        query.append(token)
        index += 1
    return " ".join(query), tags, status


def _parse_supersedes(arguments: list[str]) -> tuple[str, list[str]] | None:
    if not arguments or arguments[0].startswith("--"):
        return None
    memory_id = arguments[0]
    supersedes: list[str] = []
    index = 1
    while index < len(arguments):
        if arguments[index] != "--supersede":
            return None
        index += 1
        start = index
        while index < len(arguments) and not arguments[index].startswith("--"):
            supersedes.append(arguments[index])
            index += 1
        if index == start:
            return None
    return memory_id, supersedes


def _parse_reason(arguments: list[str]) -> tuple[str, str | None] | None:
    if not arguments or arguments[0].startswith("--"):
        return None
    if len(arguments) == 1:
        return arguments[0], None
    if arguments[1] != "--reason" or len(arguments) == 2:
        return None
    return arguments[0], " ".join(arguments[2:])


def _execute_memory_command(
    store: MemoryStore,
    query: str,
) -> tuple[bool, str]:
    """Execute an exact main-CLI memory command without invoking the model."""
    stripped = query.strip()
    if not stripped or stripped.split(maxsplit=1)[0] != "/memory":
        return False, ""
    try:
        tokens = shlex.split(stripped, posix=True)
    except ValueError:
        return True, _memory_usage("invalid quoting")
    if len(tokens) < 2:
        return True, MEMORY_USAGE

    action = tokens[1]
    arguments = tokens[2:]
    if action == "pending":
        parsed = _parse_tags_and_status(arguments, allow_status=False)
        if parsed is None or parsed[0]:
            return True, _memory_usage("invalid pending arguments")
        result = store.search("", tags=parsed[1], status="pending")
    elif action == "search":
        parsed = _parse_tags_and_status(arguments)
        if parsed is None or not parsed[0]:
            return True, _memory_usage("search requires a query")
        result = store.search(parsed[0], tags=parsed[1], status=parsed[2])
    elif action == "approve":
        parsed_approval = _parse_supersedes(arguments)
        if parsed_approval is None:
            return True, _memory_usage("invalid approve arguments")
        result = store.approve(
            parsed_approval[0],
            supersedes=parsed_approval[1],
            actor="user",
        )
    elif action in {"reject", "archive"}:
        parsed_reason = _parse_reason(arguments)
        if parsed_reason is None:
            return True, _memory_usage(f"invalid {action} arguments")
        memory_id, reason = parsed_reason
        if action == "reject":
            result = store.reject(
                memory_id,
                reason=reason or "rejected by user",
                actor="user",
            )
        else:
            result = store.archive(
                memory_id,
                reason=reason or "archived by user",
                actor="user",
            )
    else:
        return True, _memory_usage("unknown memory command")
    return True, store.render_result(result)


def _prepare_memory_context(
    store: MemoryStore,
    context: ConversationContext,
    query: str,
) -> MemoryResult:
    """Replace the request-scoped memory view for one outer user turn."""
    result = store.retrieve_for_prompt(query)
    body_limit = max(
        0,
        context.budget.max_memory_chars - len(MEMORY_CONTEXT_MARKER) - 1,
    )
    rendered = (
        store.render_prompt(result.records, max_chars=body_limit)
        if body_limit
        else ""
    )
    context.set_memory_context(rendered)
    _print_memory_diagnostics(result)
    return result


def run_cli() -> None:
    """运行交互式主代理，并在所有退出路径保存会话上下文。"""
    trigger_hooks("Setup")
    mcp_runtime = _load_mcp_runtime()
    session = None
    try:
        runtime_tools = mcp_runtime.tools if mcp_runtime is not None else TOOLS
        runtime_handlers = (
            mcp_runtime.handlers if mcp_runtime is not None else TOOL_HANDLERS
        )
        memory_store = _open_memory_store()
        print("Enter a question, press Enter to send. Type q to quit.\n")
        session = _open_session()
        session_store, session_id, session_context = session
        history = []
        with memory_runtime(memory_store, session_id):
            while True:
                try:
                    query = input("\033[36m >> \033[0m")
                except (EOFError, KeyboardInterrupt):
                    break
                if query.strip().lower() in ("q", "exit", ""):
                    break
                handled, output = _execute_memory_command(memory_store, query)
                if handled:
                    print(output)
                    print()
                    continue
                trigger_hooks("UserPromptSubmit", query)
                _prepare_memory_context(memory_store, session_context, query)
                history.append({"role": "user", "content": query})
                agent_loop(
                    history,
                    tools=runtime_tools,
                    handlers=runtime_handlers,
                    agent_name="main",
                    context=session_context,
                )
                _print_latest_response(history)
                _save_session(session_store, session_id, session_context)
                print()
    finally:
        try:
            if session is not None:
                _save_session(*session)
        finally:
            if mcp_runtime is not None:
                try:
                    mcp_runtime.close()
                except Exception:
                    print("\033[33m[mcp] MCP runtime could not close cleanly\033[0m")


if __name__ == "__main__":
    run_cli()
