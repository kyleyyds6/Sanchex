#!/usr/bin/env python3

import os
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
from context import ConversationContext
from hooks import trigger_hooks
from session_store import SessionData, SessionStore
from tools import TOOLS, TOOL_HANDLERS


def _print_latest_response(messages: list[dict]) -> None:
    """打印最终助手文本或循环终止提示。"""
    text = latest_response_text(messages)
    if text:
        print(text)


def _session_id() -> str:
    """读取显式 session ID；未设置时创建一次性会话。"""
    configured = os.getenv("SANCHEX_SESSION_ID", "").strip()
    return configured or f"main-{uuid.uuid4().hex}"


def _open_session() -> tuple[SessionStore, str, ConversationContext]:
    """加载会话摘要并构造 CLI 使用的上下文对象。"""
    session_id = _session_id()
    store = SessionStore(config.WORKDIR / ".trellis" / ".runtime" / "sessions")
    data, diagnostic = store.load(session_id)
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


def run_cli() -> None:
    """运行交互式主代理，并在所有退出路径保存会话上下文。"""
    trigger_hooks("Setup")
    print("Enter a question, press Enter to send. Type q to quit.\n")

    session_store, session_id, session_context = _open_session()
    history = []
    try:
        while True:
            try:
                query = input("\033[36ms04 >> \033[0m")
            except (EOFError, KeyboardInterrupt):
                break
            if query.strip().lower() in ("q", "exit", ""):
                break
            trigger_hooks("UserPromptSubmit", query)
            history.append({"role": "user", "content": query})
            agent_loop(
                history,
                tools=TOOLS,
                handlers=TOOL_HANDLERS,
                agent_name="main",
                context=session_context,
            )
            _print_latest_response(history)
            _save_session(session_store, session_id, session_context)
            print()
    finally:
        _save_session(session_store, session_id, session_context)


if __name__ == "__main__":
    run_cli()
