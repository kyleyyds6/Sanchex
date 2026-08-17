import os
import uuid

from .. import config
from ..context.conversation import ConversationContext
from ..sessions.store import SessionData, SessionStore


def session_id() -> str:
    """读取显式 session ID；未设置时创建一次性会话。"""
    configured = os.getenv("SANCHEX_SESSION_ID", "").strip()
    return configured or f"main-{uuid.uuid4().hex}"


def session_store() -> SessionStore:
    """构造 Sanchex 当前配置对应的会话存储。"""
    return SessionStore(config.sanchex_home() / "runtime" / "sessions")


def legacy_session_store() -> SessionStore:
    """构造迁移期只读的旧 Trellis 会话存储。"""
    return SessionStore(config.WORKDIR / ".trellis" / ".runtime" / "sessions")


def load_session(
    store: SessionStore,
    session_id: str,
) -> tuple[SessionData, str | None]:
    """优先读取新目录；仅在新档不存在时兼容读取旧目录。"""
    data, diagnostic = store.load(session_id)
    new_path = store.path_for(session_id)
    if diagnostic or new_path.exists():
        return data, diagnostic

    legacy_store = legacy_session_store()
    if legacy_store.root == store.root:
        return data, diagnostic
    if not legacy_store.path_for(session_id).is_file():
        return data, diagnostic
    return legacy_store.load(session_id)


def open_session() -> tuple[SessionStore, str, ConversationContext]:
    """加载会话摘要并构造 CLI 使用的上下文对象。"""
    active_session_id = session_id()
    store = session_store()
    data, diagnostic = load_session(store, active_session_id)
    if diagnostic:
        print(f"\033[33m[session] {diagnostic}\033[0m")
    print(f"\033[90m[session] {store.session_key(active_session_id)}\033[0m")
    context = ConversationContext(
        summary=data.summary,
        file_events=data.file_events,
        workdir=config.WORKDIR,
    )
    return store, active_session_id, context


def save_session(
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
