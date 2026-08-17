import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sanchex.mcp import runtime as mcp_runtime


BASE_TOOLS = [{
    "name": "builtin",
    "description": "Built in",
    "input_schema": {"type": "object", "properties": {}},
}]


def builtin_handler() -> str:
    return "builtin"


BASE_HANDLERS = {"builtin": builtin_handler}


def remote_tool(
    name: str,
    description: str = "Remote tool",
    schema: object | None = None,
):
    return SimpleNamespace(
        name=name,
        description=description,
        input_schema=schema or {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    )


def text_result(text: str, *, is_error: bool = False):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        structured_content=None,
        is_error=is_error,
    )


class FakeConnection:
    def __init__(
        self,
        pages: dict[str | None, tuple[list[object], str | None]],
        *,
        result: object | None = None,
        open_error: Exception | None = None,
        call_error: Exception | None = None,
    ) -> None:
        self.pages = pages
        self.result = result or text_result("remote output")
        self.open_error = open_error
        self.call_error = call_error
        self.opened = False
        self.closed = False
        self.calls: list[tuple[str, dict, float]] = []

    async def open(self) -> None:
        if self.open_error is not None:
            raise self.open_error
        self.opened = True

    async def list_tools(
        self,
        cursor: str | None,
    ) -> tuple[list[object], str | None]:
        return self.pages[cursor]

    async def call_tool(
        self,
        name: str,
        arguments: dict,
        timeout_seconds: float,
    ) -> object:
        self.calls.append((name, arguments, timeout_seconds))
        if self.call_error is not None:
            raise self.call_error
        return self.result

    async def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self, connections: dict[str, FakeConnection]) -> None:
        self.connections = connections
        self.configs: list[mcp_runtime.MCPServerConfig] = []

    def __call__(self, server: mcp_runtime.MCPServerConfig) -> FakeConnection:
        self.configs.append(server)
        return self.connections[server.server_id]


class MCPRuntimeTests(unittest.TestCase):
    def _write_config(self, root: Path, payload: object) -> Path:
        path = root / "mcp.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _load(
        self,
        path: Path,
        factory: FakeFactory,
        *,
        base_tools=None,
        base_handlers=None,
    ) -> mcp_runtime.MCPRuntime:
        return mcp_runtime.MCPRuntime.load(
            base_tools=base_tools or BASE_TOOLS,
            base_handlers=base_handlers or BASE_HANDLERS,
            config_path=path,
            workdir=path.parent,
            connection_factory=factory,
        )

    def test_missing_config_keeps_builtins_without_starting_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "missing.json"
            factory = FakeFactory({})
            runtime = self._load(path, factory)
            try:
                self.assertEqual(runtime.tools, BASE_TOOLS)
                self.assertEqual(runtime.handlers, BASE_HANDLERS)
                self.assertEqual(runtime.diagnostics, ())
                self.assertEqual(factory.configs, [])
                snapshot = runtime.tools
                snapshot[0]["input_schema"]["properties"]["mutated"] = {
                    "type": "string",
                }
                self.assertNotIn(
                    "mutated",
                    runtime.tools[0]["input_schema"]["properties"],
                )
                self.assertNotIn(
                    "mutated",
                    BASE_TOOLS[0]["input_schema"]["properties"],
                )
            finally:
                runtime.close()
                runtime.close()

    def test_sdk_connection_uses_stdio_and_http_context_lifecycles(self):
        captured: dict[str, object] = {}
        events: list[str] = []

        @asynccontextmanager
        async def fake_stdio(parameters):
            captured["stdio_parameters"] = parameters
            events.append("stdio_enter")
            try:
                yield ("stdio_read", "stdio_write")
            finally:
                events.append("stdio_exit")

        @asynccontextmanager
        async def fake_http_client(**kwargs):
            captured["http_kwargs"] = kwargs
            events.append("http_client_enter")
            try:
                yield "http_client"
            finally:
                events.append("http_client_exit")

        @asynccontextmanager
        async def fake_http_transport(url, *, http_client):
            captured["http_transport"] = (url, http_client)
            events.append("http_transport_enter")
            try:
                yield ("http_read", "http_write", None)
            finally:
                events.append("http_transport_exit")

        class FakeSDKClient:
            def __init__(self, transport, *, read_timeout_seconds):
                captured.setdefault("client_timeouts", []).append(read_timeout_seconds)
                self.transport = transport
                self.owner_task = None

            async def __aenter__(self):
                self.owner_task = asyncio.current_task()
                self.streams = await self.transport.__aenter__()
                events.append("client_enter")
                return self

            async def __aexit__(self, exc_type, exc_value, traceback):
                self.assert_owner_task()
                events.append("client_exit")
                await self.transport.__aexit__(exc_type, exc_value, traceback)

            def assert_owner_task(self):
                if asyncio.current_task() is not self.owner_task:
                    raise AssertionError("SDK client exited from a different task")

            async def list_tools(self, *, cursor, cache_mode):
                captured["list_tools"] = (cursor, cache_mode)
                return SimpleNamespace(tools=["remote"], next_cursor="next")

            async def call_tool(
                self,
                name,
                arguments,
                *,
                read_timeout_seconds,
            ):
                captured["call_tool"] = (
                    name,
                    arguments,
                    read_timeout_seconds,
                )
                return "called"

        async def exercise():
            stdio = mcp_runtime._SDKConnection(mcp_runtime.MCPServerConfig(
                server_id="stdio",
                transport="stdio",
                command="python",
                args=("server.py",),
                env=(("TOKEN", "value"),),
                cwd=Path.cwd(),
                connect_timeout_seconds=4,
                tool_timeout_seconds=7,
            ))
            await stdio.open()
            self.assertEqual(await stdio.list_tools("cursor"), (["remote"], "next"))
            self.assertEqual(await stdio.call_tool("search", {"q": "x"}, 3), "called")
            await stdio.close()
            await stdio.close()

            http = mcp_runtime._SDKConnection(mcp_runtime.MCPServerConfig(
                server_id="http",
                transport="streamable-http",
                url="https://example.test/mcp",
                headers=(("Authorization", "Bearer value"),),
                connect_timeout_seconds=5,
                tool_timeout_seconds=8,
            ))
            await http.open()
            await http.close()

        with (
            patch("mcp.Client", FakeSDKClient),
            patch("mcp.client.stdio.stdio_client", fake_stdio),
            patch(
                "mcp.client.streamable_http.create_mcp_http_client",
                fake_http_client,
            ),
            patch(
                "mcp.client.streamable_http.streamable_http_client",
                fake_http_transport,
            ),
        ):
            asyncio.run(exercise())

        parameters = captured["stdio_parameters"]
        self.assertEqual(parameters.command, "python")
        self.assertEqual(parameters.args, ["server.py"])
        self.assertEqual(parameters.env, {"TOKEN": "value"})
        self.assertEqual(captured["client_timeouts"], [7, 8])
        self.assertEqual(captured["list_tools"], ("cursor", "refresh"))
        self.assertEqual(captured["call_tool"], ("search", {"q": "x"}, 3))
        self.assertEqual(
            captured["http_transport"],
            ("https://example.test/mcp", "http_client"),
        )
        http_kwargs = captured["http_kwargs"]
        self.assertEqual(http_kwargs["headers"], {"Authorization": "Bearer value"})
        self.assertEqual(http_kwargs["timeout"].connect, 5)
        self.assertEqual(http_kwargs["timeout"].read, 8)
        self.assertLess(events.index("client_exit"), events.index("stdio_exit"))
        self.assertLess(events.index("http_transport_exit"), events.index("http_client_exit"))

    def test_stdio_and_http_config_discover_and_route_tools(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {
                    "local": {
                        "command": "${MCP_TEST_COMMAND}",
                        "args": ["${MCP_TEST_ARGUMENT}"],
                        "cwd": "${MCP_TEST_CWD}",
                        "env": {"TOKEN": "${MCP_TEST_TOKEN}"},
                        "connectTimeoutSeconds": 4,
                        "toolTimeoutSeconds": 7,
                    },
                    "remote": {
                        "transport": "streamable-http",
                        "url": "${MCP_TEST_URL}/mcp",
                        "headers": {"Authorization": "Bearer ${MCP_TEST_TOKEN}"},
                    },
                },
            })
            local = FakeConnection({None: ([remote_tool("search")], None)})
            remote = FakeConnection({None: ([remote_tool("fetch")], None)})
            factory = FakeFactory({"local": local, "remote": remote})

            with patch.dict("os.environ", {
                "MCP_TEST_TOKEN": "secret-value",
                "MCP_TEST_COMMAND": "python",
                "MCP_TEST_ARGUMENT": "server.py",
                "MCP_TEST_CWD": "servers",
                "MCP_TEST_URL": "https://example.test",
            }):
                runtime = self._load(path, factory)
            try:
                self.assertIsNotNone(runtime._loop)
                self.assertTrue(runtime._loop.is_running())
                names = [tool["name"] for tool in runtime.tools]
                self.assertEqual(names, [
                    "builtin",
                    "mcp__local__search",
                    "mcp__remote__fetch",
                ])
                output = runtime.handlers["mcp__local__search"](query="books")
                self.assertEqual(output, "remote output")
                self.assertEqual(local.calls, [("search", {"query": "books"}, 7.0)])

                local_config, remote_config = factory.configs
                self.assertEqual(local_config.transport, "stdio")
                self.assertEqual(local_config.command, "python")
                self.assertEqual(local_config.args, ("server.py",))
                self.assertEqual(local_config.env, (("TOKEN", "secret-value"),))
                self.assertEqual(local_config.cwd, (root / "servers").resolve())
                self.assertEqual(remote_config.transport, "streamable-http")
                self.assertEqual(remote_config.url, "https://example.test/mcp")
                self.assertEqual(
                    remote_config.headers,
                    (("Authorization", "Bearer secret-value"),),
                )
            finally:
                runtime.close()
            self.assertTrue(local.closed)
            self.assertTrue(remote.closed)

    def test_invalid_config_and_server_failure_are_redacted_and_isolated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            invalid_path = root / "invalid.json"
            invalid_path.write_text("{not-json", encoding="utf-8")
            invalid_runtime = self._load(invalid_path, FakeFactory({}))
            try:
                self.assertEqual(invalid_runtime.tools, BASE_TOOLS)
                self.assertIn("invalid JSON", invalid_runtime.diagnostics[0])
            finally:
                invalid_runtime.close()

            path = self._write_config(root, {
                "mcpServers": {
                    "bad\nid": {"command": "server"},
                    "missing-env": {
                        "command": "server",
                        "env": {"TOKEN": "${UNSET_MCP_SECRET}"},
                    },
                    "bad-url": {"url": "http://["},
                    "broken": {"command": "server"},
                    "healthy": {"command": "server"},
                },
            })
            broken = FakeConnection(
                {None: ([], None)},
                open_error=RuntimeError("secret-value-from-exception"),
            )
            healthy = FakeConnection({None: ([remote_tool("ok")], None)})
            factory = FakeFactory({"broken": broken, "healthy": healthy})

            runtime = self._load(path, factory)
            try:
                combined = "\n".join(runtime.diagnostics)
                self.assertIn("MCP server '<invalid>' is invalid", combined)
                self.assertNotIn("bad\nid", combined)
                self.assertIn("missing_environment", combined)
                self.assertIn("invalid_url", combined)
                self.assertIn("'broken' could not start", combined)
                self.assertNotIn("secret-value-from-exception", combined)
                self.assertIn("mcp__healthy__ok", runtime.handlers)
            finally:
                runtime.close()

    def test_invalid_cwd_resolution_is_a_server_config_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            with (
                patch.object(Path, "resolve", side_effect=OSError("bad path")),
                self.assertRaisesRegex(mcp_runtime._ConfigError, "invalid_cwd"),
            ):
                mcp_runtime._parse_server(
                    "bad-cwd",
                    {"command": "server", "cwd": "workspace"},
                    Path(temporary),
                )

    def test_discovery_timeout_isolated_from_healthy_servers(self):
        class TimeoutDiscoveryConnection(FakeConnection):
            async def list_tools(self, cursor):
                raise mcp_runtime._MCPTimeout()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {
                    "slow": {"command": "server"},
                    "healthy": {"command": "server"},
                },
            })
            slow = TimeoutDiscoveryConnection({})
            healthy = FakeConnection({None: ([remote_tool("ok")], None)})
            runtime = self._load(
                path,
                FakeFactory({"slow": slow, "healthy": healthy}),
            )
            try:
                self.assertTrue(slow.closed)
                self.assertIn(
                    "MCP server 'slow' timed out during startup and was skipped",
                    runtime.diagnostics,
                )
                self.assertIn("mcp__healthy__ok", runtime.handlers)
            finally:
                runtime.close()

    def test_paginated_discovery_skips_invalid_and_normalized_collisions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {"alpha": {"command": "server"}},
            })
            invalid = remote_tool("invalid", schema={"type": "string"})
            connection = FakeConnection({
                None: ([remote_tool("a.b"), invalid], "next"),
                "next": ([remote_tool("a b"), remote_tool("unique")], None),
            })
            factory = FakeFactory({"alpha": connection})

            runtime = self._load(path, factory)
            try:
                names = [tool["name"] for tool in runtime.tools]
                self.assertEqual(names, [
                    "builtin",
                    "mcp__alpha__a_b",
                    "mcp__alpha__unique",
                ])
                combined = "\n".join(runtime.diagnostics)
                self.assertIn("invalid tool", combined)
                self.assertIn("collided", combined)
            finally:
                runtime.close()

    def test_timeout_error_and_multimodal_results_are_normalized(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {
                    "timeout": {"command": "server", "toolTimeoutSeconds": 3},
                    "failure": {"command": "server"},
                    "media": {"command": "server"},
                },
            })
            timeout = FakeConnection(
                {None: ([remote_tool("wait")], None)},
                call_error=asyncio.TimeoutError(),
            )
            failure = FakeConnection(
                {None: ([remote_tool("fail")], None)},
                result=text_result("remote detail", is_error=True),
            )
            media = FakeConnection(
                {None: ([remote_tool("inspect")], None)},
                result=SimpleNamespace(
                    content=[
                        SimpleNamespace(type="image", mime_type="image/png", data="secret-binary"),
                        SimpleNamespace(type="text", text="visible"),
                    ],
                    structured_content=None,
                    is_error=False,
                ),
            )
            runtime = self._load(
                path,
                FakeFactory({"timeout": timeout, "failure": failure, "media": media}),
            )
            try:
                self.assertEqual(
                    runtime.handlers["mcp__timeout__wait"](query="x"),
                    "Error: Timeout (3s)",
                )
                failed = runtime.handlers["mcp__failure__fail"](query="x")
                self.assertTrue(failed.startswith("Error: MCP tool 'mcp__failure__fail'"))
                self.assertIn("remote detail", failed)
                output = runtime.handlers["mcp__media__inspect"](query="x")
                self.assertIn("[image content omitted mime_type=image/png]", output)
                self.assertIn("visible", output)
                self.assertNotIn("secret-binary", output)
            finally:
                runtime.close()

    def test_large_and_structured_results_are_bounded_before_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {
                    "large": {"command": "server"},
                    "structured": {"command": "server"},
                    "disconnect": {"command": "server"},
                },
            })
            large = FakeConnection(
                {None: ([remote_tool("read")], None)},
                result=SimpleNamespace(
                    content=[
                        SimpleNamespace(type="text", text="x" * 20_000)
                        for _ in range(mcp_runtime.MAX_RESULT_BLOCKS + 20)
                    ],
                    structured_content=None,
                    is_error=False,
                ),
            )
            structured = FakeConnection(
                {None: ([remote_tool("inspect")], None)},
                result=SimpleNamespace(
                    content=[],
                    structured_content={
                        "items": ["y" * 100_000] * 1_000,
                    },
                    is_error=False,
                ),
            )
            disconnect = FakeConnection(
                {None: ([remote_tool("fail")], None)},
                call_error=RuntimeError("transport secret"),
            )
            runtime = self._load(
                path,
                FakeFactory({
                    "large": large,
                    "structured": structured,
                    "disconnect": disconnect,
                }),
            )
            try:
                large_output = runtime.handlers["mcp__large__read"](query="x")
                structured_output = runtime.handlers["mcp__structured__inspect"](query="x")
                disconnected = runtime.handlers["mcp__disconnect__fail"](query="secret")

                self.assertLessEqual(
                    len(large_output),
                    mcp_runtime.DEFAULT_TOOL_OUTPUT_CHARS,
                )
                self.assertIn("[MCP result truncated]", large_output)
                self.assertLessEqual(
                    len(structured_output),
                    mcp_runtime.DEFAULT_TOOL_OUTPUT_CHARS,
                )
                self.assertIn("MCP", structured_output)
                self.assertEqual(
                    disconnected,
                    "Error: MCP server 'disconnect' tool call failed",
                )
                self.assertNotIn("transport secret", disconnected)
            finally:
                runtime.close()

    def test_bounded_connection_cleanup_and_stopped_loop_submission(self):
        class StuckConnection:
            def __init__(self):
                self.cancelled = False

            async def close(self):
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise

        async def close_stuck_connection(connection):
            with patch.object(mcp_runtime, "CONNECTION_CLOSE_TIMEOUT_SECONDS", 0):
                await mcp_runtime._close_connection_bounded(connection)
            await asyncio.sleep(0)

        stuck = StuckConnection()
        asyncio.run(close_stuck_connection(stuck))
        self.assertTrue(stuck.cancelled)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {"server": {"command": "server"}},
            })
            connection = FakeConnection({None: ([remote_tool("one")], None)})
            runtime = self._load(path, FakeFactory({"server": connection}))
            loop = runtime._loop
            thread = runtime._thread
            self.assertIsNotNone(loop)
            self.assertIsNotNone(thread)
            loop.call_soon_threadsafe(loop.stop)
            thread.join(1)
            coroutine = asyncio.sleep(0)
            try:
                with self.assertRaisesRegex(RuntimeError, "not available"):
                    runtime._submit(coroutine, 1)
                self.assertIsNone(coroutine.cr_frame)
            finally:
                runtime.close()

    def test_long_names_are_stable_and_runtime_close_disables_handlers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {"server": {"command": "server"}},
            })
            wire_name = "tool-" + ("x" * 200)
            connection = FakeConnection({
                None: ([remote_tool(wire_name, description="")], None),
            })
            runtime = self._load(path, FakeFactory({"server": connection}))
            public_name = runtime.tools[-1]["name"]
            handler = runtime.handlers[public_name]

            self.assertLessEqual(len(public_name), mcp_runtime.MAX_PUBLIC_TOOL_NAME_CHARS)
            self.assertLessEqual(
                len(runtime.tools[-1]["description"]),
                mcp_runtime.MAX_TOOL_DESCRIPTION_CHARS,
            )
            self.assertEqual(
                public_name,
                mcp_runtime._public_tool_name("server", wire_name),
            )
            runtime.close()
            runtime.close()

            self.assertTrue(connection.closed)
            self.assertEqual(
                handler(query="x"),
                "Error: MCP server 'server' is unavailable",
            )

    def test_global_tool_and_diagnostic_caps_bound_the_registry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {
                    "first": {"command": "server"},
                    "second": {"command": "server"},
                },
            })
            first = FakeConnection({None: ([remote_tool("one"), remote_tool("two")], None)})
            second = FakeConnection({None: ([remote_tool("three")], None)})
            with patch.object(mcp_runtime, "MAX_TOOLS", 2):
                runtime = self._load(
                    path,
                    FakeFactory({"first": first, "second": second}),
                )
            try:
                self.assertEqual(
                    [tool["name"] for tool in runtime.tools],
                    ["builtin", "mcp__first__one", "mcp__first__two"],
                )
                self.assertIn("runtime reached the 2-tool limit", "\n".join(runtime.diagnostics))
                self.assertTrue(second.closed)
            finally:
                runtime.close()

            invalid_path = self._write_config(root, {
                "mcpServers": {"invalid": {"command": "server"}},
            })
            invalid_tools = [
                remote_tool(f"bad-{index}", schema={"type": "string"})
                for index in range(8)
            ]
            invalid = FakeConnection({None: (invalid_tools, None)})
            with patch.object(mcp_runtime, "MAX_DIAGNOSTICS", 3):
                runtime = self._load(invalid_path, FakeFactory({"invalid": invalid}))
            try:
                self.assertEqual(len(runtime.diagnostics), 3)
                self.assertEqual(
                    runtime.diagnostics[-1],
                    "Additional MCP diagnostics were omitted",
                )
            finally:
                runtime.close()

    def test_configured_server_cap_skips_later_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            server_ids = [
                f"server-{index}"
                for index in range(mcp_runtime.MAX_SERVERS + 1)
            ]
            path = self._write_config(root, {
                "mcpServers": {
                    server_id: {"command": "server"}
                    for server_id in server_ids
                },
            })
            connections = {
                server_id: FakeConnection({None: ([remote_tool("tool")], None)})
                for server_id in server_ids
            }
            factory = FakeFactory(connections)
            runtime = self._load(path, factory)
            try:
                self.assertEqual(
                    [config.server_id for config in factory.configs],
                    server_ids[:mcp_runtime.MAX_SERVERS],
                )
                self.assertFalse(connections[server_ids[-1]].opened)
                self.assertIn(
                    f"MCP configuration exceeds {mcp_runtime.MAX_SERVERS} servers; "
                    "later entries were skipped",
                    runtime.diagnostics,
                )
            finally:
                runtime.close()

    def test_load_cleans_up_if_publication_raises(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = self._write_config(root, {
                "mcpServers": {"server": {"command": "server"}},
            })
            connection = FakeConnection({None: ([remote_tool("one")], None)})
            with (
                patch.object(
                    mcp_runtime.MCPRuntime,
                    "_register_tools",
                    side_effect=RuntimeError("publication failed"),
                ),
                self.assertRaisesRegex(RuntimeError, "publication failed"),
            ):
                self._load(path, FakeFactory({"server": connection}))

            self.assertTrue(connection.closed)

    def test_base_registry_must_be_unique_and_aligned(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "missing.json"
            with self.assertRaisesRegex(ValueError, "aligned and unique"):
                mcp_runtime.MCPRuntime.load(
                    base_tools=BASE_TOOLS,
                    base_handlers={},
                    config_path=path,
                    workdir=path.parent,
                    connection_factory=FakeFactory({}),
                )


if __name__ == "__main__":
    unittest.main()
