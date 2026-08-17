import asyncio
import concurrent.futures
import hashlib
import json
import math
import os
import re
import threading
import unicodedata
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

from context import DEFAULT_TOOL_OUTPUT_CHARS, bound_tool_output


DEFAULT_CONNECT_TIMEOUT_SECONDS = 10.0
DEFAULT_TOOL_TIMEOUT_SECONDS = 60.0
MAX_TIMEOUT_SECONDS = 300.0
MAX_CONFIG_CHARS = 256_000
MAX_SERVERS = 16
MAX_TOOLS = 128
MAX_TOOL_PAGES = 20
MAX_TOOL_SCHEMA_CHARS = 20_000
MAX_TOOL_DESCRIPTION_CHARS = 1_000
MAX_PUBLIC_TOOL_NAME_CHARS = 64
MAX_DIAGNOSTIC_CHARS = 1_000
MAX_DIAGNOSTICS = 64
MAX_RESULT_BLOCKS = 128
MAX_STRUCTURED_DEPTH = 12
MAX_STRUCTURED_ITEMS = 64
MAX_STRUCTURED_NODES = 256
MAX_STRUCTURED_STRING_CHARS = 4_000
LOOP_START_TIMEOUT_SECONDS = 2.0
SHUTDOWN_TIMEOUT_SECONDS = 2.0
CONNECTION_CLOSE_TIMEOUT_SECONDS = 1.5
BRIDGE_TIMEOUT_GRACE_SECONDS = 0.25
_SERVER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class _ConfigError(ValueError):
    pass


class _MCPTimeout(TimeoutError):
    pass


@dataclass(frozen=True)
class MCPServerConfig:
    server_id: str
    transport: str
    command: str | None = None
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    cwd: Path | None = None
    url: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS
    tool_timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS


class _MCPConnection(Protocol):
    async def open(self) -> None: ...

    async def list_tools(
        self,
        cursor: str | None,
    ) -> tuple[list[object], str | None]: ...

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        timeout_seconds: float,
    ) -> object: ...

    async def close(self) -> None: ...


ConnectionFactory = Callable[[MCPServerConfig], _MCPConnection]


def _consume_task(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    try:
        task.exception()
    except BaseException:
        pass


async def _close_connection_bounded(connection: _MCPConnection) -> None:
    task = asyncio.create_task(connection.close())
    try:
        done, _ = await asyncio.wait(
            {task},
            timeout=CONNECTION_CLOSE_TIMEOUT_SECONDS,
        )
    except BaseException:
        task.cancel()
        task.add_done_callback(_consume_task)
        raise
    if task in done:
        _consume_task(task)
        return
    task.cancel()
    task.add_done_callback(_consume_task)


def _bound(value: object, limit: int = MAX_DIAGNOSTIC_CHARS) -> str:
    text = str(value).replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..."


def _format_seconds(value: float) -> str:
    return str(int(value)) if value.is_integer() else f"{value:g}"


def _expand_environment(value: str) -> str:
    missing: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        resolved = os.getenv(name)
        if resolved is None:
            missing.add(name)
            return ""
        return resolved

    expanded = _ENV_REFERENCE.sub(replace, value)
    if missing:
        raise _ConfigError("missing_environment")
    return expanded


def _string_map(value: object, field: str) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise _ConfigError(f"invalid_{field}")
    result: list[tuple[str, str]] = []
    for key, item in value.items():
        if not isinstance(key, str) or not key or not isinstance(item, str):
            raise _ConfigError(f"invalid_{field}")
        result.append((key, _expand_environment(item)))
    return tuple(result)


def _timeout(value: object, field: str, default: float) -> float:
    if value is None:
        return default
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
        or value <= 0
        or value > MAX_TIMEOUT_SECONDS
    ):
        raise _ConfigError(f"invalid_{field}")
    return float(value)


def _parse_server(
    server_id: object,
    raw: object,
    workdir: Path,
) -> MCPServerConfig:
    if not isinstance(server_id, str) or not _SERVER_ID.fullmatch(server_id):
        raise _ConfigError("invalid_server_id")
    if not isinstance(raw, Mapping):
        raise _ConfigError("invalid_server_entry")

    transport = raw.get("transport")
    has_command = "command" in raw
    has_url = "url" in raw
    if transport is None:
        if has_command == has_url:
            raise _ConfigError("ambiguous_transport")
        transport = "stdio" if has_command else "streamable-http"
    if transport not in ("stdio", "streamable-http"):
        raise _ConfigError("unsupported_transport")

    common_fields = {"transport", "connectTimeoutSeconds", "toolTimeoutSeconds"}
    if transport == "stdio":
        allowed = common_fields | {"command", "args", "env", "cwd"}
        if set(raw) - allowed or has_url:
            raise _ConfigError("invalid_stdio_fields")
        command = raw.get("command")
        if not isinstance(command, str) or not command.strip():
            raise _ConfigError("invalid_command")
        command = _expand_environment(command).strip()
        if not command:
            raise _ConfigError("invalid_command")
        args = raw.get("args", [])
        if not isinstance(args, list) or any(not isinstance(item, str) for item in args):
            raise _ConfigError("invalid_args")
        args = [_expand_environment(item) for item in args]
        cwd_value = raw.get("cwd")
        if cwd_value is not None and not isinstance(cwd_value, str):
            raise _ConfigError("invalid_cwd")
        cwd = None
        if isinstance(cwd_value, str) and cwd_value.strip():
            try:
                cwd_value = _expand_environment(cwd_value)
                cwd = Path(cwd_value).expanduser()
                if not cwd.is_absolute():
                    cwd = workdir / cwd
                cwd = cwd.resolve()
            except (OSError, RuntimeError) as exc:
                raise _ConfigError("invalid_cwd") from exc
        return MCPServerConfig(
            server_id=server_id,
            transport=transport,
            command=command,
            args=tuple(args),
            env=_string_map(raw.get("env"), "env"),
            cwd=cwd,
            connect_timeout_seconds=_timeout(
                raw.get("connectTimeoutSeconds"),
                "connect_timeout",
                DEFAULT_CONNECT_TIMEOUT_SECONDS,
            ),
            tool_timeout_seconds=_timeout(
                raw.get("toolTimeoutSeconds"),
                "tool_timeout",
                DEFAULT_TOOL_TIMEOUT_SECONDS,
            ),
        )

    allowed = common_fields | {"url", "headers"}
    if set(raw) - allowed or has_command:
        raise _ConfigError("invalid_http_fields")
    url = raw.get("url")
    if not isinstance(url, str):
        raise _ConfigError("invalid_url")
    url = _expand_environment(url)
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise _ConfigError("invalid_url") from exc
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise _ConfigError("invalid_url")
    return MCPServerConfig(
        server_id=server_id,
        transport=transport,
        url=url,
        headers=_string_map(raw.get("headers"), "headers"),
        connect_timeout_seconds=_timeout(
            raw.get("connectTimeoutSeconds"),
            "connect_timeout",
            DEFAULT_CONNECT_TIMEOUT_SECONDS,
        ),
        tool_timeout_seconds=_timeout(
            raw.get("toolTimeoutSeconds"),
            "tool_timeout",
            DEFAULT_TOOL_TIMEOUT_SECONDS,
        ),
    )


def _load_server_configs(
    path: Path,
    workdir: Path,
) -> tuple[tuple[MCPServerConfig, ...], tuple[str, ...]]:
    if not path.is_file():
        return (), ()
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return (), ("MCP configuration could not be read; MCP is disabled",)
    if len(raw_text) > MAX_CONFIG_CHARS:
        return (), ("MCP configuration is too large; MCP is disabled",)
    try:
        payload = json.loads(raw_text)
    except (json.JSONDecodeError, RecursionError):
        return (), ("MCP configuration is invalid JSON; MCP is disabled",)
    if (
        not isinstance(payload, Mapping)
        or set(payload) != {"mcpServers"}
        or not isinstance(payload.get("mcpServers"), Mapping)
    ):
        return (), ("MCP configuration has an invalid top-level shape; MCP is disabled",)

    entries = list(payload["mcpServers"].items())
    diagnostics: list[str] = []
    if len(entries) > MAX_SERVERS:
        diagnostics.append(
            f"MCP configuration exceeds {MAX_SERVERS} servers; later entries were skipped"
        )
        entries = entries[:MAX_SERVERS]

    servers: list[MCPServerConfig] = []
    for server_id, raw in entries:
        safe_id = (
            server_id
            if isinstance(server_id, str) and _SERVER_ID.fullmatch(server_id)
            else "<invalid>"
        )
        try:
            servers.append(_parse_server(server_id, raw, workdir))
        except _ConfigError as exc:
            diagnostics.append(_bound(
                f"MCP server '{safe_id}' is invalid ({exc}) and was skipped"
            ))
    return tuple(servers), tuple(diagnostics)


class _SDKConnection:
    def __init__(self, server: MCPServerConfig) -> None:
        self.server = server
        self._client: Any = None
        self._owner_task: asyncio.Task[None] | None = None
        self._ready: asyncio.Event | None = None
        self._stop: asyncio.Event | None = None
        self._open_error: BaseException | None = None

    async def open(self) -> None:
        if self._owner_task is not None:
            raise RuntimeError("MCP connection is already open")
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._open_error = None
        task = asyncio.create_task(self._run_owner(self._ready, self._stop))
        task.add_done_callback(_consume_task)
        self._owner_task = task
        await self._ready.wait()
        if self._open_error is None:
            return
        error = self._open_error
        try:
            await task
        except BaseException:
            pass
        self._owner_task = None
        self._ready = None
        self._stop = None
        raise error

    async def _run_owner(
        self,
        ready: asyncio.Event,
        stop: asyncio.Event,
    ) -> None:
        stack: AsyncExitStack | None = None
        try:
            import httpx2
            from mcp import Client, StdioServerParameters
            from mcp.client.stdio import stdio_client
            from mcp.client.streamable_http import (
                create_mcp_http_client,
                streamable_http_client,
            )

            stack = AsyncExitStack()
            await stack.__aenter__()
            if self.server.transport == "stdio":
                parameters = StdioServerParameters(
                    command=self.server.command or "",
                    args=list(self.server.args),
                    env=dict(self.server.env) or None,
                    cwd=self.server.cwd,
                )
                transport = stdio_client(parameters)
            else:
                http_client_context = create_mcp_http_client(
                    headers=dict(self.server.headers) or None,
                    timeout=httpx2.Timeout(
                        self.server.connect_timeout_seconds,
                        read=self.server.tool_timeout_seconds,
                    ),
                )
                http_client = await stack.enter_async_context(http_client_context)
                transport = streamable_http_client(
                    self.server.url or "",
                    http_client=http_client,
                )
            client = Client(
                transport,
                read_timeout_seconds=self.server.tool_timeout_seconds,
            )
            self._client = await stack.enter_async_context(client)
            ready.set()
            await stop.wait()
        except BaseException as exc:
            self._open_error = exc
            raise
        finally:
            self._client = None
            ready.set()
            if stack is not None:
                await stack.aclose()

    async def list_tools(
        self,
        cursor: str | None,
    ) -> tuple[list[object], str | None]:
        client = self._client
        if client is None:
            raise RuntimeError("MCP connection is not available")
        result = await client.list_tools(cursor=cursor, cache_mode="refresh")
        return list(result.tools), result.next_cursor

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        timeout_seconds: float,
    ) -> object:
        client = self._client
        if client is None:
            raise RuntimeError("MCP connection is not available")
        return await client.call_tool(
            name,
            arguments,
            read_timeout_seconds=timeout_seconds,
        )

    async def close(self) -> None:
        task = self._owner_task
        if task is None:
            return
        stop = self._stop
        if stop is not None:
            stop.set()
        try:
            await task
        except asyncio.CancelledError:
            task.cancel()
            task.add_done_callback(_consume_task)
            raise
        except BaseException:
            pass
        finally:
            if task is self._owner_task:
                self._owner_task = None
                self._ready = None
                self._stop = None


def _field(value: object, name: str, default: object = None) -> object:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _normalized_component(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    normalized = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_value).strip("_")
    return normalized or "tool"


def _public_tool_name(server_id: str, wire_name: str) -> str:
    candidate = f"mcp__{_normalized_component(server_id)}__{_normalized_component(wire_name)}"
    if len(candidate) <= MAX_PUBLIC_TOOL_NAME_CHARS:
        return candidate
    digest = hashlib.sha256(f"{server_id}\0{wire_name}".encode("utf-8")).hexdigest()[:8]
    keep = MAX_PUBLIC_TOOL_NAME_CHARS - len(digest) - 2
    return f"{candidate[:keep]}__{digest}"


def _tool_schema(tool: object) -> tuple[str, dict[str, Any], str]:
    wire_name = _field(tool, "name")
    schema = _field(tool, "input_schema")
    description = _field(tool, "description", "")
    if not isinstance(wire_name, str) or not wire_name:
        raise ValueError("invalid tool name")
    if not isinstance(schema, Mapping):
        raise ValueError("invalid tool schema")
    try:
        serialized = json.dumps(
            schema,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        normalized_schema = json.loads(serialized)
    except (TypeError, ValueError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("invalid tool schema") from exc
    if len(serialized) > MAX_TOOL_SCHEMA_CHARS:
        raise ValueError("tool schema too large")
    if normalized_schema.get("type") not in (None, "object"):
        raise ValueError("tool input must be an object")
    normalized_schema.setdefault("type", "object")
    normalized_schema.setdefault("properties", {})
    if not isinstance(normalized_schema["properties"], dict):
        raise ValueError("invalid tool properties")
    required = normalized_schema.get("required", [])
    if (
        not isinstance(required, list)
        or any(not isinstance(name, str) or not name for name in required)
        or any(name not in normalized_schema["properties"] for name in required)
    ):
        raise ValueError("invalid required fields")
    if description is None:
        description = ""
    if not isinstance(description, str):
        raise ValueError("invalid tool description")
    return wire_name, normalized_schema, _bound(description, MAX_TOOL_DESCRIPTION_CHARS)


def _block_text(block: object) -> str:
    block_type = _field(block, "type", "unknown")
    if block_type == "text":
        text = _field(block, "text", "")
        return text if isinstance(text, str) else "[invalid MCP text content omitted]"
    if block_type == "resource":
        resource = _field(block, "resource")
        text = _field(resource, "text")
        if isinstance(text, str):
            return text
        uri = _field(resource, "uri", "unknown")
        return f"[embedded resource omitted uri={_bound(uri, 200)}]"
    if block_type == "resource_link":
        uri = _field(block, "uri", "unknown")
        name = _field(block, "name", "resource")
        return f"[resource link name={_bound(name, 100)} uri={_bound(uri, 200)}]"
    if block_type in ("image", "audio"):
        mime_type = _field(block, "mime_type", "unknown")
        return f"[{block_type} content omitted mime_type={_bound(mime_type, 100)}]"
    return f"[MCP content type {_bound(block_type, 50)} omitted]"


def _bounded_content_text(content: list[object], max_chars: int) -> str:
    marker = "\n[MCP result truncated]"
    chunks: list[str] = []
    used = 0
    truncated = len(content) > MAX_RESULT_BLOCKS
    for block in content[:MAX_RESULT_BLOCKS]:
        piece = _block_text(block)
        if not piece:
            continue
        separator = "\n" if chunks else ""
        available = max_chars - used - len(separator)
        if available <= 0:
            truncated = True
            break
        chunks.append(separator)
        if len(piece) > available:
            chunks.append(piece[:available])
            used = max_chars
            truncated = True
            break
        chunks.append(piece)
        used += len(separator) + len(piece)
    text = "".join(chunks)
    if truncated:
        available = max(0, max_chars - len(marker))
        text = text[:available] + marker[:max_chars]
    return text.strip()


def _normalize_structured(
    value: object,
    state: list[int],
    depth: int = 0,
) -> object:
    if depth > MAX_STRUCTURED_DEPTH or state[0] >= MAX_STRUCTURED_NODES:
        return "[MCP value omitted]"
    state[0] += 1
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite structured value")
        return value
    if isinstance(value, str):
        if len(value) <= MAX_STRUCTURED_STRING_CHARS:
            return value
        return value[:MAX_STRUCTURED_STRING_CHARS - 3] + "..."
    if isinstance(value, Mapping):
        normalized: dict[str, object] = {}
        truncated = False
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_STRUCTURED_ITEMS:
                truncated = True
                break
            if not isinstance(key, str):
                raise TypeError("structured keys must be strings")
            safe_key = (
                key if len(key) <= 256 else key[:253] + "..."
            )
            normalized[safe_key] = _normalize_structured(item, state, depth + 1)
        if truncated:
            normalized["__mcp_truncated__"] = True
        return normalized
    if isinstance(value, (list, tuple)):
        normalized_items = [
            _normalize_structured(item, state, depth + 1)
            for item in value[:MAX_STRUCTURED_ITEMS]
        ]
        if len(value) > MAX_STRUCTURED_ITEMS:
            normalized_items.append("[additional MCP values omitted]")
        return normalized_items
    raise TypeError("unsupported structured value")


def _bounded_structured_text(value: object, max_chars: int) -> str:
    marker = "\n[MCP structured result truncated]"
    try:
        normalized = _normalize_structured(value, [0])
        encoder = json.JSONEncoder(
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        chunks: list[str] = []
        used = 0
        truncated = False
        for chunk in encoder.iterencode(normalized):
            available = max_chars - used
            if len(chunk) > available:
                chunks.append(chunk[:max(0, available)])
                truncated = True
                break
            chunks.append(chunk)
            used += len(chunk)
    except (TypeError, ValueError, RecursionError):
        return "[structured MCP result omitted]"
    text = "".join(chunks)
    if truncated:
        available = max(0, max_chars - len(marker))
        text = text[:available] + marker[:max_chars]
    return text


def _result_text(result: object, source: str) -> tuple[str, bool]:
    is_error = bool(_field(result, "is_error", False))
    content = _field(result, "content", [])
    max_chars = MAX_DIAGNOSTIC_CHARS if is_error else DEFAULT_TOOL_OUTPUT_CHARS
    text = ""
    if isinstance(content, list):
        text = _bounded_content_text(content, max_chars)
    if not text:
        structured = _field(result, "structured_content")
        if structured is not None:
            text = _bounded_structured_text(structured, max_chars)
    text = text.strip() or "(no output)"
    if is_error:
        return _bound(text), True
    return bound_tool_output(
        text,
        source=source,
        max_chars=DEFAULT_TOOL_OUTPUT_CHARS,
    ), False


class MCPRuntime:
    """Expose async MCP sessions as aligned synchronous Sanchex tool registries."""

    def __init__(
        self,
        base_tools: list[dict[str, Any]],
        base_handlers: Mapping[str, Callable[..., str]],
        servers: tuple[MCPServerConfig, ...],
        diagnostics: tuple[str, ...],
        connection_factory: ConnectionFactory,
    ) -> None:
        schema_names = [tool.get("name") for tool in base_tools]
        if (
            any(not isinstance(name, str) or not name for name in schema_names)
            or len(schema_names) != len(set(schema_names))
            or set(schema_names) != set(base_handlers)
        ):
            raise ValueError("base tool schemas and handlers must be aligned and unique")
        self._tools = deepcopy(base_tools)
        self._handlers = dict(base_handlers)
        self._servers = servers
        self._diagnostics = list(diagnostics[:MAX_DIAGNOSTICS])
        self._diagnostics_truncated = len(diagnostics) > MAX_DIAGNOSTICS
        self._registered_mcp_tools = 0
        self._tool_limit_reported = False
        self._connection_factory = connection_factory
        self._connections: dict[str, _MCPConnection] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._state_lock = threading.Lock()
        self._submitted: set[concurrent.futures.Future[Any]] = set()
        self._closed = False

    @classmethod
    def load(
        cls,
        *,
        base_tools: list[dict[str, Any]],
        base_handlers: Mapping[str, Callable[..., str]],
        config_path: Path,
        workdir: Path,
        connection_factory: ConnectionFactory | None = None,
    ) -> "MCPRuntime":
        servers, diagnostics = _load_server_configs(config_path, workdir)
        runtime = cls(
            base_tools,
            base_handlers,
            servers,
            diagnostics,
            connection_factory or _SDKConnection,
        )
        try:
            runtime._start()
        except BaseException:
            runtime.close()
            raise
        return runtime

    @property
    def tools(self) -> list[dict[str, Any]]:
        return deepcopy(self._tools)

    @property
    def handlers(self) -> dict[str, Callable[..., str]]:
        return dict(self._handlers)

    @property
    def diagnostics(self) -> tuple[str, ...]:
        return tuple(self._diagnostics)

    def __enter__(self) -> "MCPRuntime":
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.close()

    def _add_diagnostic(self, message: object) -> None:
        if self._diagnostics_truncated:
            return
        if len(self._diagnostics) < MAX_DIAGNOSTICS - 1:
            self._diagnostics.append(_bound(message))
            return
        self._diagnostics.append("Additional MCP diagnostics were omitted")
        self._diagnostics_truncated = True

    def _start(self) -> None:
        if not self._servers:
            return
        self._start_loop()
        if self._loop is None:
            self._add_diagnostic("MCP runtime could not start; MCP is disabled")
            return

        for server in self._servers:
            try:
                tools, truncated = self._submit(
                    self._open_server(server),
                    server.connect_timeout_seconds,
                )
            except _MCPTimeout:
                self._add_diagnostic(
                    f"MCP server '{server.server_id}' timed out during startup and was skipped"
                )
                continue
            except Exception:
                self._add_diagnostic(
                    f"MCP server '{server.server_id}' could not start and was skipped"
                )
                continue

            if truncated:
                self._add_diagnostic(
                    f"MCP server '{server.server_id}' exceeded the tool limit; later tools were skipped"
                )
            registered = self._register_tools(server, tools)
            if registered == 0:
                try:
                    self._submit(self._drop_server(server.server_id), SHUTDOWN_TIMEOUT_SECONDS)
                except Exception:
                    pass

    def _start_loop(self) -> None:
        def run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            loop.call_soon(self._ready.set)
            try:
                loop.run_forever()
            finally:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    done, _ = loop.run_until_complete(asyncio.wait(
                        pending,
                        timeout=SHUTDOWN_TIMEOUT_SECONDS,
                    ))
                    for task in done:
                        _consume_task(task)
                loop.close()

        self._thread = threading.Thread(
            target=run,
            name="sanchex-mcp",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(LOOP_START_TIMEOUT_SECONDS)

    def _submit(
        self,
        coroutine,
        timeout_seconds: float,
        *,
        allow_closed: bool = False,
    ):
        loop = self._loop
        if (
            loop is None
            or not loop.is_running()
            or (self._closed and not allow_closed)
        ):
            coroutine.close()
            raise RuntimeError("MCP runtime is not available")
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine, loop)
        except BaseException:
            coroutine.close()
            raise
        with self._state_lock:
            self._submitted.add(future)
        future.add_done_callback(self._discard_future)
        try:
            return future.result(timeout=timeout_seconds)
        except TimeoutError as exc:
            future.cancel()
            raise _MCPTimeout from exc

    def _discard_future(self, future: concurrent.futures.Future[Any]) -> None:
        with self._state_lock:
            self._submitted.discard(future)

    async def _open_server(
        self,
        server: MCPServerConfig,
    ) -> tuple[list[object], bool]:
        connection = self._connection_factory(server)
        try:
            await connection.open()
            tools: list[object] = []
            cursor: str | None = None
            seen_cursors: set[str] = set()
            truncated = False
            for _ in range(MAX_TOOL_PAGES):
                page, next_cursor = await connection.list_tools(cursor)
                if not isinstance(page, list):
                    raise ValueError("invalid MCP tool page")
                remaining = MAX_TOOLS - len(tools)
                tools.extend(page[:remaining])
                if len(page) > remaining:
                    truncated = True
                    break
                if next_cursor is None:
                    break
                if not isinstance(next_cursor, str) or next_cursor in seen_cursors:
                    raise ValueError("invalid MCP pagination cursor")
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            else:
                truncated = True
            self._connections[server.server_id] = connection
            self._locks[server.server_id] = asyncio.Lock()
            return tools, truncated
        except BaseException:
            try:
                await _close_connection_bounded(connection)
            except BaseException:
                pass
            raise

    def _register_tools(self, server: MCPServerConfig, remote_tools: list[object]) -> int:
        registered = 0
        for remote_tool in remote_tools:
            if self._registered_mcp_tools >= MAX_TOOLS:
                if not self._tool_limit_reported:
                    self._add_diagnostic(
                        f"MCP runtime reached the {MAX_TOOLS}-tool limit; later tools were skipped"
                    )
                    self._tool_limit_reported = True
                break
            try:
                wire_name, schema, description = _tool_schema(remote_tool)
            except Exception:
                self._add_diagnostic(
                    f"MCP server '{server.server_id}' exposed an invalid tool that was skipped"
                )
                continue
            public_name = _public_tool_name(server.server_id, wire_name)
            if public_name in self._handlers:
                self._add_diagnostic(
                    f"MCP tool '{public_name}' collided with an existing tool and was skipped"
                )
                continue
            self._tools.append({
                "name": public_name,
                "description": description or _bound(
                    f"MCP tool '{wire_name}' from server '{server.server_id}'.",
                    MAX_TOOL_DESCRIPTION_CHARS,
                ),
                "input_schema": schema,
            })
            self._handlers[public_name] = self._make_handler(
                public_name,
                server.server_id,
                wire_name,
                server.tool_timeout_seconds,
            )
            registered += 1
            self._registered_mcp_tools += 1
        return registered

    def _make_handler(
        self,
        public_name: str,
        server_id: str,
        wire_name: str,
        timeout_seconds: float,
    ) -> Callable[..., str]:
        def handler(**arguments: Any) -> str:
            return self._invoke(
                public_name,
                server_id,
                wire_name,
                dict(arguments),
                timeout_seconds,
            )

        return handler

    def _invoke(
        self,
        public_name: str,
        server_id: str,
        wire_name: str,
        arguments: dict[str, Any],
        timeout_seconds: float,
    ) -> str:
        if self._closed or server_id not in self._connections:
            return f"Error: MCP server '{server_id}' is unavailable"
        try:
            result = self._submit(
                self._call_server(server_id, wire_name, arguments, timeout_seconds),
                timeout_seconds + BRIDGE_TIMEOUT_GRACE_SECONDS,
            )
        except _MCPTimeout:
            return f"Error: Timeout ({_format_seconds(timeout_seconds)}s)"
        except Exception:
            return f"Error: MCP server '{server_id}' tool call failed"

        text, is_error = _result_text(result, public_name)
        if is_error:
            return _bound(
                f"Error: MCP tool '{public_name}' failed: {text}"
            )
        return text

    async def _call_server(
        self,
        server_id: str,
        wire_name: str,
        arguments: dict[str, Any],
        timeout_seconds: float,
    ) -> object:
        connection = self._connections[server_id]
        async with self._locks[server_id]:
            try:
                return await connection.call_tool(
                    wire_name,
                    arguments,
                    timeout_seconds,
                )
            except (TimeoutError, asyncio.TimeoutError) as exc:
                raise _MCPTimeout from exc

    async def _drop_server(self, server_id: str) -> None:
        connection = self._connections.pop(server_id, None)
        self._locks.pop(server_id, None)
        if connection is not None:
            await _close_connection_bounded(connection)

    async def _close_all(self) -> None:
        connections = list(reversed(self._connections.values()))
        self._connections.clear()
        self._locks.clear()
        if connections:
            await asyncio.gather(
                *(_close_connection_bounded(connection) for connection in connections),
                return_exceptions=True,
            )

    def close(self) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            pending = list(self._submitted)
        for future in pending:
            future.cancel()

        loop = self._loop
        thread = self._thread
        if loop is not None and loop.is_running():
            try:
                self._submit(
                    self._close_all(),
                    SHUTDOWN_TIMEOUT_SECONDS,
                    allow_closed=True,
                )
            except Exception:
                pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass
        if thread is not None:
            thread.join(SHUTDOWN_TIMEOUT_SECONDS)
        self._loop = None
        self._thread = None
