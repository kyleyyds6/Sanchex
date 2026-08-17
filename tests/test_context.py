import json
import unittest
from copy import deepcopy
from pathlib import Path

from sanchex.context import (
    ContextBudget,
    ConversationContext,
    bound_tool_output,
    redact_sensitive_text,
)
from sanchex.context.conversation import (
    MEMORY_CONTEXT_MARKER,
    SESSION_CONTEXT_MARKER,
    _group_messages,
)


class ContextBudgetTests(unittest.TestCase):
    def test_memory_context_is_ephemeral_bounded_and_redacted(self):
        messages = [{"role": "user", "content": "continue"}]
        original = deepcopy(messages)
        context = ConversationContext(
            budget=ContextBudget(max_chars=1_000, max_memory_chars=140),
            summary="session summary",
        )
        context.set_memory_context(
            "Approved memories\n- api_key=memory-secret " + ("x" * 300)
        )

        view = context.build_request("system", messages)
        encoded = json.dumps(view.messages, ensure_ascii=False)
        summary, events = context.export_state()

        self.assertEqual(messages, original)
        self.assertIn(MEMORY_CONTEXT_MARKER, encoded)
        self.assertIn(SESSION_CONTEXT_MARKER, encoded)
        self.assertNotIn("memory-secret", encoded)
        self.assertIn("[redacted]", encoded)
        self.assertEqual(summary, "session summary")
        self.assertEqual(events, [])
        memory_block = encoded.split(MEMORY_CONTEXT_MARKER, 1)[1]
        self.assertLess(len(memory_block), 200)

    def test_replacing_memory_context_with_empty_prevents_cross_turn_leakage(self):
        context = ConversationContext()
        messages = [{"role": "user", "content": "next request"}]
        context.set_memory_context("first-turn-memory")
        first = context.build_request("system", messages)

        context.set_memory_context("")
        second = context.build_request("system", messages)

        self.assertIn(MEMORY_CONTEXT_MARKER, json.dumps(first.messages))
        self.assertNotIn(MEMORY_CONTEXT_MARKER, json.dumps(second.messages))
        self.assertNotIn("first-turn-memory", json.dumps(second.messages))

    def test_memory_context_respects_total_budget_and_keeps_latest_prompt(self):
        context = ConversationContext(
            budget=ContextBudget(
                max_chars=500,
                max_summary_chars=120,
                max_memory_chars=160,
            ),
            summary="summary " * 40,
        )
        context.set_memory_context("memory " * 80)
        messages = [
            {"role": "user", "content": "old " * 100},
            {"role": "assistant", "content": "answer " * 80},
            {"role": "user", "content": "latest request"},
        ]

        view = context.build_request("system", messages)
        encoded = json.dumps(view.messages)

        self.assertLessEqual(view.report.request_chars, 500)
        self.assertFalse(view.report.over_budget)
        self.assertIn("latest request", encoded)
        self.assertIn(MEMORY_CONTEXT_MARKER, encoded)

    def test_unclipped_request_is_an_equal_copy(self):
        messages = [{"role": "user", "content": "hello"}]
        context = ConversationContext(budget=ContextBudget(max_chars=1_000))

        view = context.build_request("system", messages)

        self.assertEqual(view.messages, messages)
        self.assertIsNot(view.messages, messages)
        self.assertIsNot(view.messages[0], messages[0])
        self.assertEqual(view.report.dropped_messages, 0)
        self.assertFalse(view.report.over_budget)

    def test_budgeting_keeps_latest_prompt_and_tool_exchange_atomic(self):
        messages = [
            {"role": "user", "content": "old request " * 50},
            {"role": "assistant", "content": "old response " * 50},
            {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "write-1",
                    "name": "write_file",
                    "input": {"path": "notes.txt", "content": "saved"},
                }],
            },
            {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "write-1",
                    "content": "Wrote notes.txt",
                }],
            },
            {"role": "user", "content": "latest request"},
        ]
        original = deepcopy(messages)
        context = ConversationContext(
            budget=ContextBudget(
                max_chars=650,
                max_summary_chars=180,
                max_summary_item_chars=80,
            )
        )

        view = context.build_request("system", messages)
        encoded = json.dumps(view.messages, ensure_ascii=False)

        self.assertEqual(messages, original)
        self.assertGreaterEqual(view.report.dropped_messages, 2)
        self.assertFalse(view.report.over_budget)
        self.assertIn("latest request", encoded)
        self.assertIn('"type": "tool_use"', encoded)
        self.assertIn('"type": "tool_result"', encoded)
        self.assertEqual(encoded.count("write-1"), 2)
        tool_use_index = next(
            index
            for index, message in enumerate(view.messages)
            if '"tool_use"' in json.dumps(message)
        )
        result_message = view.messages[tool_use_index + 1]
        self.assertEqual(result_message["content"][0]["type"], "tool_result")
        self.assertEqual(result_message["content"][0]["tool_use_id"], "write-1")
        self.assertIn(
            SESSION_CONTEXT_MARKER,
            json.dumps(result_message["content"][1]),
        )

    def test_older_state_change_outlives_ordinary_history(self):
        messages = [
            {"role": "user", "content": "old request " * 100},
            {"role": "assistant", "content": "old answer " * 100},
            {"role": "user", "content": "save the note"},
            {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "write-critical",
                    "name": "write_file",
                    "input": {"path": "note.txt", "content": "value"},
                }],
            },
            {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "write-critical",
                    "content": "Wrote note.txt",
                }],
            },
            {"role": "assistant", "content": "saved"},
            {"role": "user", "content": "read it"},
            {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "read-latest",
                    "name": "read_file",
                    "input": {"path": "note.txt"},
                }],
            },
            {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "read-latest",
                    "content": "value",
                }],
            },
            {"role": "assistant", "content": "read complete"},
            {"role": "user", "content": "latest question"},
        ]
        context = ConversationContext(
            budget=ContextBudget(max_chars=900, max_summary_chars=160)
        )

        view = context.build_request("system", messages)
        encoded = json.dumps(view.messages)

        self.assertEqual(view.system, "system")
        self.assertGreater(view.report.dropped_messages, 0)
        self.assertIn("write-critical", encoded)
        self.assertIn("read-latest", encoded)
        self.assertIn("latest question", encoded)

    def test_dropped_history_summary_is_deterministic_and_redacted(self):
        messages = [
            {
                "role": "user",
                "content": '{"api_key": "super secret value"} ' + ("old " * 150),
            },
            {"role": "assistant", "content": "acknowledged " * 80},
            {"role": "user", "content": "continue from here"},
        ]
        budget = ContextBudget(
            max_chars=700,
            max_summary_chars=300,
            max_summary_item_chars=100,
        )
        first = ConversationContext(budget=budget)
        second = ConversationContext(budget=budget)

        first_view = first.build_request("system", messages)
        second_view = second.build_request("system", messages)

        self.assertEqual(first.summary, second.summary)
        self.assertNotIn("super secret value", first.summary)
        self.assertIn("[redacted]", first.summary)
        self.assertTrue(first_view.report.summary_updated)
        self.assertEqual(first_view.messages, second_view.messages)

    def test_redaction_covers_quoted_values_and_bearer_tokens(self):
        source = (
            "token='value with spaces'; "
            '"password": "another secret"; '
            "Authorization: Bearer abcdefghijklmnop"
        )

        redacted = redact_sensitive_text(source)

        self.assertNotIn("value with spaces", redacted)
        self.assertNotIn("another secret", redacted)
        self.assertNotIn("abcdefghijklmnop", redacted)
        self.assertEqual(redacted.count("[redacted]"), 3)

    def test_tool_exchange_group_requires_matching_ids(self):
        mismatched = [
            {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "tool-a",
                    "name": "read_file",
                    "input": {"path": "a.txt"},
                }],
            },
            {
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "tool-b",
                    "content": "wrong result",
                }],
            },
        ]

        groups = _group_messages(mismatched)

        self.assertEqual(len(groups), 2)
        self.assertTrue(all(group.message_count == 1 for group in groups))

    def test_file_events_store_metadata_only_and_are_injected(self):
        context = ConversationContext(
            budget=ContextBudget(max_chars=1_000, max_event_field_chars=80),
            workdir=Path.cwd(),
        )
        context.record_tool_event(
            "write_file",
            {"path": "notes/session.txt", "content": "TOP_SECRET_CONTENT"},
            status="ok",
            output_size=24,
        )
        context.record_tool_event(
            "edit_file",
            {
                "path": "notes/session.txt",
                "old_text": "TOP_SECRET_CONTENT",
                "new_text": "REPLACEMENT_SECRET",
            },
            status="api_key=edit-secret",
            output_size=20,
        )

        summary, events = context.export_state()
        view = context.build_request(
            "system",
            [{"role": "user", "content": "what changed?"}],
        )
        serialized_events = json.dumps(events, ensure_ascii=False)
        serialized_view = json.dumps(view.messages, ensure_ascii=False)

        self.assertEqual(summary, "")
        self.assertEqual(events[0]["op"], "write")
        self.assertEqual(events[0]["path"], "notes/session.txt")
        self.assertIn("content_chars=18", events[0]["detail"])
        self.assertEqual(events[1]["op"], "edit")
        self.assertIn("old_chars=18,new_chars=18", events[1]["detail"])
        self.assertNotIn("edit-secret", events[1]["status"])
        self.assertNotIn("TOP_SECRET_CONTENT", serialized_events)
        self.assertNotIn("REPLACEMENT_SECRET", serialized_events)
        self.assertIn(SESSION_CONTEXT_MARKER, serialized_view)
        self.assertIn("Recent file operations", serialized_view)

    def test_file_events_reject_paths_outside_workspace(self):
        context = ConversationContext(
            workdir=Path.cwd(),
            file_events=[{
                "seq": 1,
                "op": "read",
                "path": "../api_key=path-secret.txt",
                "detail": 'token="detail secret"',
                "status": "ok",
                "output_size": 1,
            }],
        )

        context.record_tool_event(
            "read_file",
            {"path": "../outside.txt"},
            status="ok",
        )

        serialized = json.dumps(context.file_events, ensure_ascii=False)
        self.assertEqual(context.file_events[0]["path"], "<outside-workspace>")
        self.assertEqual(context.file_events[1]["path"], "<outside-workspace>")
        self.assertNotIn("path-secret", serialized)
        self.assertNotIn("detail secret", serialized)

    def test_small_summary_budget_keeps_complete_context_marker(self):
        context = ConversationContext(
            budget=ContextBudget(max_chars=500, max_summary_chars=5),
            summary="remember this",
        )

        view = context.build_request(
            "system",
            [{"role": "user", "content": "continue"}],
        )

        self.assertIn(SESSION_CONTEXT_MARKER, json.dumps(view.messages))

    def test_system_larger_than_budget_is_reported(self):
        context = ConversationContext(budget=ContextBudget(max_chars=10))

        view = context.build_request("system is too large", [])

        self.assertTrue(view.report.over_budget)
        self.assertEqual(view.messages, [])
        self.assertEqual(view.system, "system is too large")

    def test_tool_output_is_bounded_with_source_and_error_is_preserved(self):
        output = "head-" + ("x" * 200) + "-tail"

        bounded = bound_tool_output(output, source="bash", max_chars=80)
        error = "Error: " + ("failure " * 30)

        self.assertLessEqual(len(bounded), 80)
        self.assertIn("[truncated source=bash", bounded)
        self.assertTrue(bounded.startswith("head-"))
        self.assertTrue(bounded.endswith("-tail"))
        self.assertEqual(
            bound_tool_output(error, source="bash", max_chars=40),
            error,
        )


if __name__ == "__main__":
    unittest.main()
