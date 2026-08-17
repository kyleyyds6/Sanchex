import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sanchex import app as main
from sanchex import config
from sanchex.context import ConversationContext
from sanchex.context.conversation import MEMORY_CONTEXT_MARKER
from sanchex.memory import MemoryStore
from sanchex.sessions import SessionData, SessionStore


class MainSessionTests(unittest.TestCase):
    def test_memory_commands_are_exact_direct_cli_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = MemoryStore(Path(temporary))
            proposed = store.propose("project_fact", "Python 3.14", ["runtime"])
            memory_id = proposed.records[0].memory_id

            ordinary = main._execute_memory_command(store, "/memoryish search Python")
            pending = main._execute_memory_command(store, "/memory pending --tag runtime")
            malformed = main._execute_memory_command(store, "/memory pending --status all")
            approved = main._execute_memory_command(store, f"/memory approve {memory_id}")
            searched = main._execute_memory_command(
                store,
                "/memory search Python --tag runtime --status active",
            )

        self.assertEqual(ordinary, (False, ""))
        self.assertTrue(pending[0])
        self.assertEqual(json.loads(pending[1])["memories"][0]["id"], memory_id)
        self.assertIn("Memory commands:", malformed[1])
        self.assertTrue(json.loads(approved[1])["changed"])
        self.assertEqual(json.loads(searched[1])["memories"][0]["id"], memory_id)

    def test_memory_is_shared_across_sessions_and_cleared_on_no_match(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = MemoryStore(Path(temporary) / "memory")
            proposed = store.propose(
                "project_fact",
                "The service uses SQLite",
                ["database"],
            )
            store.approve(proposed.records[0].memory_id)
            first = ConversationContext()
            second = ConversationContext()

            main._prepare_memory_context(store, first, "SQLite database")
            main._prepare_memory_context(store, second, "SQLite")
            first_view = first.build_request(
                "system",
                [{"role": "user", "content": "continue"}],
            )
            second_view = second.build_request(
                "system",
                [{"role": "user", "content": "continue"}],
            )
            main._prepare_memory_context(store, first, "unrelated request")
            cleared_view = first.build_request(
                "system",
                [{"role": "user", "content": "next"}],
            )

        self.assertIn(MEMORY_CONTEXT_MARKER, json.dumps(first_view.messages))
        self.assertIn(MEMORY_CONTEXT_MARKER, json.dumps(second_view.messages))
        self.assertNotIn(MEMORY_CONTEXT_MARKER, json.dumps(cleared_view.messages))

    def test_memory_startup_repairs_projection_and_bounds_diagnostics(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            root = workdir / ".sanchex" / "runtime" / "memory"
            root.mkdir(parents=True)
            (root / "events.jsonl").write_text(
                "\n".join("{bad" for _ in range(100)),
                encoding="utf-8",
            )
            output = io.StringIO()
            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {"SANCHEX_HOME": ""}),
                redirect_stdout(output),
            ):
                store = main._open_memory_store()
            rendered = output.getvalue()
            self.assertTrue(store.markdown_path.is_file())
            self.assertIn("invalid_json", rendered)
            self.assertIn("Additional memory diagnostics omitted", rendered)
            self.assertLessEqual(len(rendered), 12_100)

    def test_explicit_session_restores_summary_and_file_events(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {
                    "SANCHEX_HOME": "",
                    "SANCHEX_SESSION_ID": "resume-me",
                }),
                redirect_stdout(io.StringIO()),
            ):
                store, session_id, context = main._open_session()
                context.summary = "remembered decision"
                context.record_tool_event(
                    "read_file",
                    {"path": "notes.txt", "limit": 10},
                    status="ok",
                    output_size=42,
                )
                main._save_session(store, session_id, context)
                _, reopened_id, reopened = main._open_session()
                session_path_exists = store.path_for(session_id).is_file()

        self.assertEqual(reopened_id, "resume-me")
        self.assertEqual(reopened.summary, "remembered decision")
        self.assertEqual(reopened.file_events[0]["path"], "notes.txt")
        self.assertEqual(store.root, (workdir / ".sanchex" / "runtime" / "sessions").resolve())
        self.assertTrue(session_path_exists)

    def test_default_session_ids_are_one_shot(self):
        with patch.dict(os.environ, {}, clear=True):
            first = main._session_id()
            second = main._session_id()

        self.assertTrue(first.startswith("main-"))
        self.assertTrue(second.startswith("main-"))
        self.assertNotEqual(first, second)

    def test_corrupt_explicit_session_starts_empty_with_diagnostic(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            sessions = workdir / ".sanchex" / "runtime" / "sessions"
            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {
                    "SANCHEX_HOME": "",
                    "SANCHEX_SESSION_ID": "broken",
                }),
            ):
                with redirect_stdout(io.StringIO()):
                    store, session_id, _ = main._open_session()
                store.root.mkdir(parents=True, exist_ok=True)
                store.path_for(session_id).write_text("{broken", encoding="utf-8")
                output = io.StringIO()
                with redirect_stdout(output):
                    _, _, context = main._open_session()

        self.assertEqual(context.summary, "")
        self.assertEqual(context.file_events, [])
        self.assertIn("Session data is unreadable", output.getvalue())
        self.assertTrue(sessions.is_relative_to(workdir))

    def test_custom_home_writes_relative_and_absolute_locations(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary).resolve()
            cases = (
                ("relative-home", workdir / "relative-home"),
                (str(workdir / "absolute-home"), workdir / "absolute-home"),
            )
            for configured, expected_home in cases:
                with (
                    self.subTest(configured=configured),
                    patch.object(config, "WORKDIR", workdir),
                    patch.dict(os.environ, {
                        "SANCHEX_HOME": configured,
                        "SANCHEX_SESSION_ID": f"custom-{expected_home.name}",
                    }),
                    redirect_stdout(io.StringIO()),
                ):
                    store, session_id, context = main._open_session()
                    main._save_session(store, session_id, context)

                self.assertEqual(
                    store.root,
                    (expected_home / "runtime" / "sessions").resolve(),
                )
                self.assertTrue(store.path_for(session_id).is_file())

    def test_legacy_session_is_loaded_then_saved_to_new_home(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary).resolve()
            legacy_store = SessionStore(
                workdir / ".trellis" / ".runtime" / "sessions"
            )
            legacy_store.save(SessionData(
                session_id="legacy-session",
                summary="legacy summary",
            ))
            legacy_path = legacy_store.path_for("legacy-session")

            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {
                    "SANCHEX_HOME": "",
                    "SANCHEX_SESSION_ID": "legacy-session",
                }),
                redirect_stdout(io.StringIO()),
            ):
                store, session_id, context = main._open_session()
                main._save_session(store, session_id, context)

            self.assertEqual(context.summary, "legacy summary")
            self.assertTrue(store.path_for(session_id).is_file())
            self.assertTrue(legacy_path.is_file())

    def test_corrupt_new_session_does_not_fall_back_to_legacy(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary).resolve()
            new_store = SessionStore(workdir / ".sanchex" / "runtime" / "sessions")
            legacy_store = SessionStore(
                workdir / ".trellis" / ".runtime" / "sessions"
            )
            legacy_store.save(SessionData(
                session_id="prefer-new",
                summary="stale legacy summary",
            ))
            new_store.root.mkdir(parents=True, exist_ok=True)
            new_store.path_for("prefer-new").write_text("{broken", encoding="utf-8")

            output = io.StringIO()
            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {
                    "SANCHEX_HOME": "",
                    "SANCHEX_SESSION_ID": "prefer-new",
                }),
                redirect_stdout(output),
            ):
                _, _, context = main._open_session()

        self.assertEqual(context.summary, "")
        self.assertIn("Session data is unreadable", output.getvalue())
        self.assertNotIn("stale legacy summary", context.summary)

    def test_cli_saves_session_when_input_ends(self):
        store = object()
        context = object()
        runtime = SimpleNamespace(
            tools=main.TOOLS,
            handlers=main.TOOL_HANDLERS,
            diagnostics=(),
            close=unittest.mock.Mock(),
        )
        with (
            patch.object(main, "trigger_hooks"),
            patch.object(main.MCPRuntime, "load", return_value=runtime),
            patch.object(main, "_open_memory_store", return_value=object()),
            patch.object(main, "_open_session", return_value=(store, "session", context)),
            patch.object(main, "_save_session") as save_session,
            patch("builtins.input", side_effect=EOFError),
            redirect_stdout(io.StringIO()),
        ):
            main.run_cli()

        save_session.assert_called_once_with(store, "session", context)
        runtime.close.assert_called_once_with()

    def test_cli_uses_merged_mcp_registries_and_prints_diagnostics(self):
        store = object()
        context = ConversationContext()
        merged_tools = [{"name": "mcp__demo__ping", "input_schema": {"type": "object"}}]
        merged_handlers = {"mcp__demo__ping": lambda: "pong"}
        runtime = SimpleNamespace(
            tools=merged_tools,
            handlers=merged_handlers,
            diagnostics=("one server was skipped",),
            close=unittest.mock.Mock(),
        )
        output = io.StringIO()
        with (
            patch.object(main, "trigger_hooks"),
            patch.object(main.MCPRuntime, "load", return_value=runtime) as load_runtime,
            patch.object(main, "_open_memory_store", return_value=object()),
            patch.object(main, "_open_session", return_value=(store, "session", context)),
            patch.object(main, "_save_session"),
            patch.object(main, "_prepare_memory_context"),
            patch.object(main, "agent_loop") as run_agent,
            patch.object(main, "_print_latest_response"),
            patch("builtins.input", side_effect=["use mcp", "q"]),
            redirect_stdout(output),
        ):
            main.run_cli()

        load_runtime.assert_called_once_with(
            base_tools=main.TOOLS,
            base_handlers=main.TOOL_HANDLERS,
            config_path=config.mcp_config_path(),
            workdir=config.WORKDIR,
        )
        self.assertIs(run_agent.call_args.kwargs["tools"], merged_tools)
        self.assertIs(run_agent.call_args.kwargs["handlers"], merged_handlers)
        self.assertIn("[mcp] one server was skipped", output.getvalue())
        runtime.close.assert_called_once_with()

    def test_cli_degrades_to_builtins_when_mcp_setup_fails(self):
        store = object()
        context = object()
        output = io.StringIO()
        with (
            patch.object(main, "trigger_hooks"),
            patch.object(main.MCPRuntime, "load", side_effect=RuntimeError("secret")),
            patch.object(main, "_open_memory_store", return_value=object()),
            patch.object(main, "_open_session", return_value=(store, "session", context)),
            patch.object(main, "_save_session") as save_session,
            patch("builtins.input", side_effect=KeyboardInterrupt),
            redirect_stdout(output),
        ):
            main.run_cli()

        save_session.assert_called_once_with(store, "session", context)
        self.assertIn("MCP runtime could not initialize", output.getvalue())
        self.assertNotIn("secret", output.getvalue())

    def test_cli_closes_mcp_when_memory_startup_or_session_save_fails(self):
        startup_runtime = SimpleNamespace(
            tools=main.TOOLS,
            handlers=main.TOOL_HANDLERS,
            diagnostics=(),
            close=unittest.mock.Mock(),
        )
        with (
            patch.object(main, "trigger_hooks"),
            patch.object(main.MCPRuntime, "load", return_value=startup_runtime),
            patch.object(
                main,
                "_open_memory_store",
                side_effect=OSError("memory unavailable"),
            ),
            patch.object(main, "_open_session") as open_session,
            self.assertRaises(OSError),
            redirect_stdout(io.StringIO()),
        ):
            main.run_cli()

        open_session.assert_not_called()
        startup_runtime.close.assert_called_once_with()

        save_runtime = SimpleNamespace(
            tools=main.TOOLS,
            handlers=main.TOOL_HANDLERS,
            diagnostics=(),
            close=unittest.mock.Mock(),
        )
        with (
            patch.object(main, "trigger_hooks"),
            patch.object(main.MCPRuntime, "load", return_value=save_runtime),
            patch.object(main, "_open_memory_store", return_value=object()),
            patch.object(
                main,
                "_open_session",
                return_value=(object(), "session", object()),
            ),
            patch.object(
                main,
                "_save_session",
                side_effect=OSError("save unavailable"),
            ),
            patch("builtins.input", side_effect=EOFError),
            self.assertRaises(OSError),
            redirect_stdout(io.StringIO()),
        ):
            main.run_cli()

        save_runtime.close.assert_called_once_with()

    def test_cli_review_command_never_enters_model_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            memory = MemoryStore(Path(temporary) / "memory")
            candidate = memory.propose("project_fact", "Direct review only")
            memory_id = candidate.records[0].memory_id
            session_context = ConversationContext()
            runtime = SimpleNamespace(
                tools=main.TOOLS,
                handlers=main.TOOL_HANDLERS,
                diagnostics=(),
                close=unittest.mock.Mock(),
            )
            with (
                patch.object(main, "trigger_hooks"),
                patch.object(main.MCPRuntime, "load", return_value=runtime),
                patch.object(main, "_open_memory_store", return_value=memory),
                patch.object(
                    main,
                    "_open_session",
                    return_value=(object(), "session", session_context),
                ),
                patch.object(main, "_save_session"),
                patch.object(main, "agent_loop") as run_agent,
                patch(
                    "builtins.input",
                    side_effect=[f"/memory approve {memory_id}", "q"],
                ),
                redirect_stdout(io.StringIO()),
            ):
                main.run_cli()
            self.assertEqual(memory.load().find(memory_id).status, "active")
            run_agent.assert_not_called()


if __name__ == "__main__":
    unittest.main()
