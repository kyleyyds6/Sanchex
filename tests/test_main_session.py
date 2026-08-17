import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import config
import main
from session_store import SessionData, SessionStore


class MainSessionTests(unittest.TestCase):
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
        with (
            patch.object(main, "trigger_hooks"),
            patch.object(main, "_open_session", return_value=(store, "session", context)),
            patch.object(main, "_save_session") as save_session,
            patch("builtins.input", side_effect=EOFError),
            redirect_stdout(io.StringIO()),
        ):
            main.run_cli()

        save_session.assert_called_once_with(store, "session", context)


if __name__ == "__main__":
    unittest.main()
