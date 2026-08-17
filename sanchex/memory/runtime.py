import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Protocol, Sequence

from .models import MemoryResult


class MemoryStoreProtocol(Protocol):
    def propose(
        self,
        memory_type: str,
        content: str,
        tags: Sequence[str] | None = None,
        *,
        actor: str = "main",
        source_ref: str = "session:unknown",
        expires_at: str | None = None,
        conflicts_with: Sequence[str] | None = None,
    ) -> MemoryResult: ...

    def search(
        self,
        query: str = "",
        *,
        tags: Sequence[str] | None = None,
        status: str = "active",
        memory_type: str | None = None,
        limit: int = 20,
    ) -> MemoryResult: ...

    @staticmethod
    def render_result(result: MemoryResult, *, max_chars: int = 12_000) -> str: ...


@dataclass(frozen=True)
class MemoryRuntime:
    store: MemoryStoreProtocol
    source_ref: str


_MEMORY_RUNTIME: ContextVar[MemoryRuntime | None] = ContextVar(
    "memory_runtime",
    default=None,
)


def memory_source_ref(session_id: object) -> str:
    """Create opaque provenance without persisting the raw session ID."""
    raw = str(session_id).encode("utf-8", errors="replace")
    return f"session:{hashlib.sha256(raw).hexdigest()[:12]}"


@contextmanager
def memory_runtime(
    store: MemoryStoreProtocol,
    session_id: object,
) -> Iterator[MemoryRuntime]:
    runtime = MemoryRuntime(store=store, source_ref=memory_source_ref(session_id))
    token = _MEMORY_RUNTIME.set(runtime)
    try:
        yield runtime
    finally:
        _MEMORY_RUNTIME.reset(token)


@contextmanager
def isolated_memory_runtime() -> Iterator[None]:
    token = _MEMORY_RUNTIME.set(None)
    try:
        yield
    finally:
        _MEMORY_RUNTIME.reset(token)


def current_memory_runtime() -> MemoryRuntime | None:
    return _MEMORY_RUNTIME.get()
