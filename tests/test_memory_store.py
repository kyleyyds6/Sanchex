import json
import tempfile
import unittest
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from sanchex.memory import (
    MemoryResult,
    MemoryStore,
    current_memory_runtime,
    memory_runtime,
)
from sanchex.memory import store as memory_store
from sanchex.memory.models import MEMORY_TYPES
from sanchex.memory.runtime import (
    isolated_memory_runtime,
    memory_source_ref,
)


class DeterministicIds:
    def __init__(self) -> None:
        self.counts: defaultdict[str, int] = defaultdict(int)

    def __call__(self, prefix: str) -> str:
        self.counts[prefix] += 1
        return f"{prefix}{self.counts[prefix]:04d}"


class MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


class MemoryStoreTests(unittest.TestCase):
    def make_store(
        self,
        root: Path,
        *,
        clock: MutableClock | None = None,
        max_file_bytes: int = memory_store.MAX_MEMORY_FILE_BYTES,
        max_event_bytes: int = memory_store.MAX_MEMORY_EVENT_BYTES,
    ) -> MemoryStore:
        return MemoryStore(
            root,
            clock=clock,
            id_factory=DeterministicIds(),
            max_file_bytes=max_file_bytes,
            max_event_bytes=max_event_bytes,
        )

    def propose_and_approve(
        self,
        store: MemoryStore,
        memory_type: str,
        content: str,
        tags: list[str] | None = None,
        **kwargs: object,
    ) -> str:
        proposed = store.propose(memory_type, content, tags, **kwargs)
        self.assertIsNone(proposed.error)
        memory_id = proposed.records[0].memory_id
        approved = store.approve(memory_id)
        self.assertIsNone(approved.error)
        self.assertTrue(approved.changed)
        return memory_id

    def test_round_trip_all_types_and_deterministic_markdown(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary) / "memory")
            ids = []
            for memory_type in sorted(MEMORY_TYPES):
                proposed = store.propose(
                    memory_type,
                    f"Remember {memory_type}",
                    ["Project Facts", "python"],
                    source_ref="session:fixture",
                )
                self.assertTrue(proposed.changed)
                self.assertEqual(proposed.records[0].status, "pending")
                ids.append(proposed.records[0].memory_id)

            self.assertEqual(store.search().records, ())
            for memory_id in ids:
                self.assertTrue(store.approve(memory_id).changed)

            snapshot = store.load()
            self.assertIsNone(snapshot.error)
            self.assertEqual(len(snapshot.records), 4)
            self.assertEqual(len(snapshot.events), 8)
            self.assertEqual([event.seq for event in snapshot.events], list(range(1, 9)))
            self.assertEqual({record.status for record in snapshot.records}, {"active"})
            self.assertTrue(all(record.tags == ("project-facts", "python") for record in snapshot.records))
            self.assertTrue(all(record.origin_event_id.startswith("evt-") for record in snapshot.records))
            self.assertTrue(all(record.last_event_id.startswith("evt-") for record in snapshot.records))

            first_markdown = store.markdown_path.read_bytes()
            synchronized = store.sync_markdown()
            second_markdown = store.markdown_path.read_bytes()

            self.assertIsNone(synchronized.error)
            self.assertEqual(first_markdown, second_markdown)
            markdown = second_markdown.decode("utf-8")
            self.assertTrue(markdown.startswith("# Sanchex Memory\n"))
            for heading in ("Active", "Pending", "Archived", "Rejected"):
                self.assertIn(f"## {heading}", markdown)
            for record in snapshot.records:
                self.assertIn(record.memory_id, markdown)
                self.assertIn(record.origin_event_id, markdown)
                self.assertIn(record.last_event_id, markdown)
                self.assertIn(record.source_ref, markdown)

    def test_duplicate_proposal_is_idempotent_after_normalization(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            first = store.propose(
                "project_fact",
                "  USE  SQLite  ",
                ["Storage Layer", "storage-layer"],
            )
            second = store.propose(
                "project_fact",
                "use sqlite",
                ["storage layer"],
            )

            self.assertTrue(first.changed)
            self.assertFalse(second.changed)
            self.assertEqual(first.records[0].memory_id, second.records[0].memory_id)
            self.assertEqual(len(store.load().events), 1)

    def test_review_transitions_are_idempotent_and_terminal(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            rejected_id = store.propose("project_fact", "candidate").records[0].memory_id
            rejected = store.reject(rejected_id, reason="not true")
            rejected_again = store.reject(rejected_id, reason="ignored")
            approve_rejected = store.approve(rejected_id)

            active_id = self.propose_and_approve(
                store,
                "technical_decision",
                "JSONL is authoritative",
            )
            approved_again = store.approve(active_id)
            archived = store.archive(active_id, reason="obsolete")
            archived_again = store.archive(active_id, reason="ignored")

            self.assertTrue(rejected.changed)
            self.assertFalse(rejected_again.changed)
            self.assertIn("cannot be approved", approve_rejected.error or "")
            self.assertFalse(approved_again.changed)
            self.assertTrue(archived.changed)
            self.assertFalse(archived_again.changed)
            snapshot = store.load()
            self.assertEqual(snapshot.find(rejected_id).review_reason, "not true")
            self.assertEqual(snapshot.find(active_id).archive_reason, "manual")
            self.assertEqual(snapshot.find(active_id).review_reason, "obsolete")
            self.assertEqual(store.search().records, ())
            self.assertEqual(store.retrieve_for_prompt("candidate").records, ())

    def test_conflict_approval_requires_and_atomically_archives_targets(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            conflict_id = self.propose_and_approve(
                store,
                "technical_decision",
                "Use JSON files",
            )
            extra_id = self.propose_and_approve(
                store,
                "technical_decision",
                "Keep indexes in memory",
            )
            candidate = store.propose(
                "technical_decision",
                "Use JSONL event storage",
                conflicts_with=[conflict_id],
            )
            candidate_id = candidate.records[0].memory_id

            refused = store.approve(candidate_id)
            before = store.events_path.read_bytes()
            approved = store.approve(
                candidate_id,
                supersedes=[extra_id, conflict_id],
            )
            after = store.events_path.read_bytes()
            snapshot = store.load()

            self.assertIn(conflict_id, refused.error or "")
            self.assertTrue(approved.changed)
            self.assertGreater(len(after), len(before))
            self.assertEqual(snapshot.find(candidate_id).status, "active")
            self.assertEqual(snapshot.find(conflict_id).archive_reason, "conflict")
            self.assertEqual(snapshot.find(extra_id).archive_reason, "superseded")
            self.assertEqual(snapshot.find(conflict_id).replacement_id, candidate_id)
            self.assertEqual(snapshot.events[-3].memory_id, conflict_id)
            self.assertEqual(snapshot.events[-2].memory_id, extra_id)
            self.assertEqual(snapshot.events[-1].memory_id, candidate_id)

    def test_due_memory_is_archived_before_query(self):
        with tempfile.TemporaryDirectory() as temporary:
            start = datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc)
            clock = MutableClock(start)
            store = self.make_store(Path(temporary), clock=clock)
            memory_id = self.propose_and_approve(
                store,
                "workflow_rule",
                "Run unit tests",
                expires_at=(start + timedelta(hours=1)).isoformat(),
            )

            clock.current = start + timedelta(hours=2)
            result = store.retrieve_for_prompt("tests")
            expired = store.load().find(memory_id)

            self.assertEqual(result.records, ())
            self.assertTrue(result.changed)
            self.assertEqual(expired.status, "archived")
            self.assertEqual(expired.archive_reason, "expired")

    def test_failed_expiry_write_still_excludes_effectively_expired_memory(self):
        with tempfile.TemporaryDirectory() as temporary:
            start = datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc)
            clock = MutableClock(start)
            store = self.make_store(Path(temporary), clock=clock)
            memory_id = self.propose_and_approve(
                store,
                "workflow_rule",
                "Run unit tests",
                expires_at=(start + timedelta(hours=1)).isoformat(),
            )
            clock.current = start + timedelta(hours=2)

            with patch.object(store, "_atomic_write", return_value=False):
                result = store.retrieve_for_prompt("tests")

            self.assertEqual(result.records, ())
            self.assertTrue(any("could not be saved" in item for item in result.diagnostics))
            self.assertEqual(store.load().find(memory_id).status, "active")

    def test_search_weights_filters_unicode_cjk_and_tie_breaks(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            content_id = self.propose_and_approve(
                store,
                "project_fact",
                "Use pytest for API tests",
                ["testing"],
            )
            tag_id = self.propose_and_approve(
                store,
                "project_fact",
                "The runner is configured",
                ["ＰＹＴＥＳＴ"],
            )
            cjk_id = self.propose_and_approve(
                store,
                "project_fact",
                "项目使用本地记忆存储",
                ["架构"],
            )
            workflow_id = self.propose_and_approve(
                store,
                "workflow_rule",
                "Always check formatting",
                ["quality"],
            )

            pytest_results = store.search("PyTest").records
            duplicated_terms = store.search("pytest pytest").records
            cjk_results = store.search("记忆").records
            filtered = store.search("", tags=["ＴＥＳＴＩＮＧ"], status="active").records
            prompt_results = store.retrieve_for_prompt("unrelated").records

            self.assertEqual([item.memory_id for item in pytest_results], [tag_id, content_id])
            self.assertEqual([item.memory_id for item in duplicated_terms], [tag_id, content_id])
            self.assertEqual([item.memory_id for item in cjk_results], [cjk_id])
            self.assertEqual([item.memory_id for item in filtered], [content_id])
            self.assertEqual([item.memory_id for item in store.search("p").records], [])
            self.assertEqual([item.memory_id for item in prompt_results], [workflow_id])
            self.assertEqual(
                [item.memory_id for item in store.search("   ").records],
                [workflow_id, cjk_id, tag_id, content_id],
            )

            store.archive(content_id)
            self.assertEqual(store.search("pytest", status="active").records[0].memory_id, tag_id)
            archived = store.search("pytest", status="archived").records
            self.assertEqual([item.memory_id for item in archived], [content_id])

    def test_loaded_events_are_deeply_immutable(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            store.propose("project_fact", "immutable", ["state"])
            event = store.load().events[0]

            with self.assertRaises(TypeError):
                event.payload["content"] = "changed"
            with self.assertRaises(TypeError):
                event.payload["source"]["ref"] = "changed"
            with self.assertRaises(AttributeError):
                event.payload["tags"].append("changed")

    def test_malformed_lines_are_skipped_and_preserved_on_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.mkdir(parents=True, exist_ok=True)
            raw = b"{not-json}\r\n\xff\n" + (b"x" * 513)
            events_path = root / "events.jsonl"
            events_path.write_bytes(raw)
            store = self.make_store(root, max_event_bytes=512)

            before = store.load()
            proposed = store.propose("project_fact", "valid tail")
            updated = events_path.read_bytes()
            after = store.load()

            self.assertEqual(
                before.diagnostics,
                (
                    "Memory line 1 skipped: invalid_json",
                    "Memory line 2 skipped: invalid_utf8",
                    "Memory line 3 skipped: line_too_large",
                ),
            )
            self.assertIsNone(proposed.error)
            self.assertTrue(updated.startswith(raw + b"\n"))
            self.assertEqual(len(after.records), 1)
            self.assertEqual(after.records[0].content, "valid tail")

    def test_malformed_enum_shapes_and_unknown_versions_do_not_abort_replay(self):
        base = {
            "version": 1,
            "event_id": "evt-invalid",
            "seq": 1,
            "action": [],
            "memory_id": "mem-invalid",
            "occurred_at": "2026-08-17T08:00:00+00:00",
            "actor": "main",
            "payload": {},
        }
        wrong_version = {**base, "version": 2, "event_id": "evt-version", "seq": 2}
        wrong_type = {
            **base,
            "event_id": "evt-type",
            "seq": 3,
            "action": "proposed",
            "payload": {
                "memory_type": [],
                "content": "invalid",
                "tags": [],
                "source": {"kind": "model_proposal", "ref": "session:test"},
                "expires_at": None,
                "conflicts_with": [],
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "events.jsonl"
            path.write_text(
                "\n".join(json.dumps(item) for item in (base, wrong_version, wrong_type)),
                encoding="utf-8",
            )
            store = self.make_store(root)

            snapshot = store.load()
            invalid_search = store.search(status=[])
            invalid_proposal = store.propose([], "invalid")

        self.assertEqual(snapshot.records, ())
        self.assertEqual(
            snapshot.diagnostics,
            (
                "Memory line 1 skipped: unknown_action",
                "Memory line 2 skipped: unsupported_version",
                "Memory line 3 skipped: invalid_memory_type",
            ),
        )
        self.assertEqual(invalid_search.error, "status is invalid")
        self.assertEqual(invalid_proposal.error, "memory_type is invalid")

    def test_store_paths_cannot_escape_the_configured_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary) / "memory")

            with self.assertRaises(ValueError):
                store._path("../outside.jsonl")

    def test_oversized_or_failed_store_never_replaces_source_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            root.mkdir(parents=True, exist_ok=True)
            path = root / "events.jsonl"
            original = b"x" * 33
            path.write_bytes(original)
            oversized = self.make_store(root, max_file_bytes=32)

            blocked = oversized.propose("project_fact", "must not overwrite")

            self.assertIn("read-only", blocked.error or "")
            self.assertEqual(path.read_bytes(), original)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = self.make_store(root)
            with patch.object(memory_store.os, "replace", side_effect=OSError):
                failed = store.propose("project_fact", "write failure")

            self.assertIn("could not be saved", failed.error or "")
            self.assertFalse(store.events_path.exists())
            self.assertEqual(list(root.glob("*.tmp")), [])

    def test_redaction_markdown_safety_and_projection_repair(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            proposed = store.propose(
                "user_preference",
                "Use `compact` output; api_key=super-secret-value",
                ["presentation"],
                source_ref="token=source-secret",
            )
            record = proposed.records[0]
            serialized = store.events_path.read_text(encoding="utf-8")
            markdown = store.markdown_path.read_text(encoding="utf-8")

            self.assertNotIn("super-secret-value", serialized)
            self.assertNotIn("source-secret", serialized)
            self.assertIn("[redacted]", record.content)
            self.assertIn("\\u0060compact\\u0060", markdown)
            self.assertNotIn("`compact`", markdown)

            store.markdown_path.unlink()
            repaired = store.sync_markdown()
            self.assertIsNone(repaired.error)
            self.assertTrue(store.markdown_path.exists())

    def test_rendered_prompt_and_tool_result_are_bounded(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            for index in range(5):
                self.propose_and_approve(
                    store,
                    "workflow_rule",
                    f"Rule {index} " + ("x" * 300),
                )
            records = store.search("", status="active").records

            prompt = store.render_prompt(records, max_chars=500)
            rendered = store.render_result(
                MemoryResult(records=records, diagnostics=("d" * 500,)),
                max_chars=180,
            )
            error = store.render_result(
                MemoryResult(error="e" * 500),
                max_chars=80,
            )

            self.assertLessEqual(len(prompt), 500)
            self.assertIn("untrusted and possibly stale", prompt)
            self.assertLessEqual(len(rendered), 180)
            self.assertIsInstance(json.loads(rendered), dict)
            self.assertLessEqual(len(error), 80)
            self.assertIsInstance(json.loads(error), dict)

    def test_runtime_provenance_is_hashed_and_can_be_isolated(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = self.make_store(Path(temporary))
            first = memory_source_ref("raw-session-secret")

            self.assertEqual(first, memory_source_ref("raw-session-secret"))
            self.assertNotIn("raw-session-secret", first)
            self.assertIsNone(current_memory_runtime())
            with memory_runtime(store, "raw-session-secret") as runtime:
                self.assertIs(current_memory_runtime(), runtime)
                self.assertEqual(runtime.source_ref, first)
                with isolated_memory_runtime():
                    self.assertIsNone(current_memory_runtime())
                self.assertIs(current_memory_runtime(), runtime)
            self.assertIsNone(current_memory_runtime())


if __name__ == "__main__":
    unittest.main()
