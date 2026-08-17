import asyncio
import concurrent.futures
import threading
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from copy import deepcopy
from pathlib import Path
from typing import Any, Protocol

from .config import (
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    DEFAULT_TOOL_TIMEOUT_SECONDS,
    MAX_CONFIG_CHARS,
    MAX_SERVERS,
    MAX_TIMEOUT_SECONDS,
    ConfigError as _ConfigError,
    MCPServerConfig,
    load_server_configs as _load_server_configs,
    parse_server as _parse_server,
)
from .result import (
    DEFAULT_TOOL_OUTPUT_CHARS,
    MAX_DIAGNOSTIC_CHARS,
    MAX_PUBLIC_TOOL_NAME_CHARS,
    MAX_RESULT_BLOCKS,
    MAX_STRUCTURED_DEPTH,
    MAX_STRUCTURED_ITEMS,
    MAX_STRUCTURED_NODES,
    MAX_STRUCTURED_STRING_CHARS,
    MAX_TOOL_DESCRIPTION_CHARS,
    MAX_TOOL_SCHEMA_CHARS,
    bound as _bound,
    public_tool_name as _public_tool_name,
    result_text as _result_text,
    tool_schema as _tool_schema,
)


MAX_TOOLS = 128
MAX_TOOL_PAGES = 20
MAX_DIAGNOSTICS = 64
LOOP_START_TIMEOUT_SECONDS = 2.0
SHUTDOWN_TIMEOUT_SECONDS = 2.0
CONNECTION_CLOSE_TIMEOUT_SECONDS = 1.5
BRIDGE_TIMEOUT_GRACE_SECONDS = 0.25


class _MCPTimeout(TimeoutError):
    pass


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


def _format_seconds(value: float) -> str:
    return str(int(value)) if value.is_integer() else f"{value:g}"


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
