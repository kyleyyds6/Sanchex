import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import config
import main


class MainSessionTests(unittest.TestCase):
    def test_explicit_session_restores_summary_and_file_events(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {"SANCHEX_SESSION_ID": "resume-me"}),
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

        self.assertEqual(reopened_id, "resume-me")
        self.assertEqual(reopened.summary, "remembered decision")
        self.assertEqual(reopened.file_events[0]["path"], "notes.txt")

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
            sessions = workdir / ".trellis" / ".runtime" / "sessions"
            with (
                patch.object(config, "WORKDIR", workdir),
                patch.dict(os.environ, {"SANCHEX_SESSION_ID": "broken"}),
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
