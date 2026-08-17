#!/usr/bin/env python3

from . import config

try:
    import readline
    readline.parse_and_bind('set bind-tty-special-chars off')
    readline.parse_and_bind('set input-meta on')
    readline.parse_and_bind('set output-meta on')
    readline.parse_and_bind('set convert-meta off')
except ImportError:
    pass

from .agents.main.loop import agent_loop, latest_response_text
from .agents.main.runtime import MainAgent, MainTurn
from .cli.memory_commands import (
    MEMORY_USAGE,
    execute_memory_command as _execute_memory_command,
    memory_usage as _memory_usage,
    parse_reason as _parse_reason,
    parse_supersedes as _parse_supersedes,
    parse_tags_and_status as _parse_tags_and_status,
)
from .cli.sessions import (
    legacy_session_store as _legacy_session_store,
    load_session as _load_session,
    open_session as _open_session,
    save_session as _save_session,
    session_id as _session_id,
    session_store as _session_store,
)
from .context.conversation import MEMORY_CONTEXT_MARKER, ConversationContext
from .hooks.runtime import trigger_hooks
from .mcp.runtime import MCPRuntime
from .memory.store import MemoryResult, MemoryStore, memory_runtime
from .tools.registry import TOOLS, TOOL_HANDLERS


def _print_latest_response(messages: list[dict]) -> None:
    """打印最终助手文本或循环终止提示。"""
    text = latest_response_text(messages)
    if text:
        print(text)


def _memory_store() -> MemoryStore:
    """Construct the shared local memory store for all CLI sessions."""
    return MemoryStore(config.sanchex_home() / "runtime" / "memory")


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
        main_agent = MainAgent(
            tools=runtime_tools,
            handlers=runtime_handlers,
            loop=agent_loop,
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
                main_agent.run(MainTurn(
                    messages=history,
                    agent_name="main",
                    context=session_context,
                ))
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
