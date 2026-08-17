import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sanchex.sessions import SessionData, SessionStore
from sanchex.sessions.store import SESSION_VERSION


class SessionStoreTests(unittest.TestCase):
    def test_save_and_load_normalizes_bounded_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "sessions"
            store = SessionStore(
                root,
                max_summary_chars=100,
                max_file_events=2,
                max_event_field_chars=20,
            )
            events = [
                {
                    "seq": index,
                    "op": "read",
                    "path": f"folder/{index}-a-very-long-name.txt",
                    "detail": "full",
                    "status": "ok",
                    "output_size": index,
                }
                for index in range(3)
            ]

            diagnostic = store.save(SessionData(
                session_id="session-a",
                summary="api_key=super-secret-value",
                file_events=events,
            ))
            loaded, load_diagnostic = store.load("session-a")

            self.assertIsNone(diagnostic)
            self.assertIsNone(load_diagnostic)
            self.assertEqual(loaded.session_id, "session-a")
            self.assertNotIn("super-secret-value", loaded.summary)
            self.assertIn("[redacted]", loaded.summary)
            self.assertEqual([event["seq"] for event in loaded.file_events], [1, 2])
            self.assertTrue(all(len(event["path"]) <= 20 for event in loaded.file_events))
            self.assertEqual(list(root.glob("*.tmp")), [])

    def test_missing_and_corrupt_archives_fall_back_to_empty_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary))

            missing, missing_diagnostic = store.load("missing")
            store.root.mkdir(parents=True, exist_ok=True)
            store.path_for("broken").write_text("{not-json", encoding="utf-8")
            broken, broken_diagnostic = store.load("broken")

            self.assertEqual(missing, SessionData(session_id="missing"))
            self.assertIsNone(missing_diagnostic)
            self.assertEqual(broken, SessionData(session_id="broken"))
            self.assertEqual(
                broken_diagnostic,
                "Session data is unreadable; starting with empty context",
            )

    def test_unsupported_version_falls_back_without_overwriting_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary))
            store.root.mkdir(parents=True, exist_ok=True)
            path = store.path_for("old")
            payload = {
                "version": SESSION_VERSION + 1,
                "session_key": store.session_key("old"),
                "summary": "old summary",
                "file_events": [],
            }
            path.write_text(json.dumps(payload), encoding="utf-8")

            loaded, diagnostic = store.load("old")

            self.assertEqual(loaded, SessionData(session_id="old"))
            self.assertEqual(
                diagnostic,
                "Session version is unsupported; starting with empty context",
            )
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), payload)

    def test_session_paths_are_isolated_and_stay_inside_store(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            store = SessionStore(root)

            first = store.path_for("../../session-a")
            second = store.path_for("session-b")

            self.assertNotEqual(first, second)
            self.assertTrue(first.is_relative_to(root))
            self.assertTrue(second.is_relative_to(root))

    def test_session_key_redacts_accidental_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary))

            key = store.session_key("api_key=super-secret-session")

            self.assertNotIn("super-secret-session", key)
            self.assertIn("api_key_redacted", key)

    def test_loaded_event_fields_are_redacted_and_paths_are_contained(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary))
            diagnostic = store.save(SessionData(
                session_id="event-secrets",
                file_events=[{
                    "seq": 1,
                    "op": "read",
                    "path": "../api_key=path-secret.txt",
                    "detail": 'token="detail secret"',
                    "status": "ok",
                    "output_size": 10,
                }],
            ))

            loaded, load_diagnostic = store.load("event-secrets")
            serialized = json.dumps(loaded.file_events, ensure_ascii=False)

            self.assertIsNone(diagnostic)
            self.assertIsNone(load_diagnostic)
            self.assertEqual(loaded.file_events[0]["path"], "<outside-workspace>")
            self.assertNotIn("path-secret", serialized)
            self.assertNotIn("detail secret", serialized)

    def test_archive_disappearing_during_load_is_treated_as_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = SessionStore(Path(temporary))
            store.root.mkdir(parents=True, exist_ok=True)
            store.path_for("racing").write_text("{}", encoding="utf-8")

            with patch.object(Path, "read_text", side_effect=FileNotFoundError):
                loaded, diagnostic = store.load("racing")

            self.assertEqual(loaded, SessionData(session_id="racing"))
            self.assertIsNone(diagnostic)


if __name__ == "__main__":
    unittest.main()
