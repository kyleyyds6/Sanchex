import unittest
from unittest.mock import patch

from sanchex import config
from sanchex.agents.subagent import runtime as subagent
from sanchex.context import ConversationContext
from sanchex.context.conversation import MEMORY_CONTEXT_MARKER
from sanchex.memory import (
    MemoryStore,
    current_memory_runtime,
    memory_runtime,
)


class SubagentContextTests(unittest.TestCase):
    @staticmethod
    def _complete(messages, **kwargs):
        messages.append({
            "role": "assistant",
            "content": [{"type": "text", "text": "done"}],
        })
        return messages

    def test_default_context_is_isolated_and_delegation_stays_non_recursive(self):
        calls = []

        def complete(messages, **kwargs):
            calls.append(kwargs)
            return self._complete(messages, **kwargs)

        with patch.object(subagent, "agent_loop", side_effect=complete):
            result = subagent.run_subagent_task("inspect this")

        self.assertEqual(result, "done")
        self.assertIsInstance(calls[0]["context"], ConversationContext)
        self.assertEqual(
            calls[0]["context"].budget.max_tool_output_chars,
            subagent.DEFAULT_MAX_OUTPUT_CHARS,
        )
        tool_names = {tool["name"] for tool in calls[0]["tools"]}
        self.assertEqual(tool_names, subagent.DEFAULT_SUBAGENT_TOOL_NAMES)
        self.assertEqual(set(calls[0]["handlers"]), tool_names)
        self.assertTrue(tool_names.isdisjoint(subagent.FORBIDDEN_SUBAGENT_TOOL_NAMES))
        self.assertIn("Task kind: research", calls[0]["system"])

    def test_explicit_context_is_forwarded(self):
        context = ConversationContext(summary="isolated summary")
        calls = []

        def complete(messages, **kwargs):
            calls.append(kwargs)
            return self._complete(messages, **kwargs)

        with patch.object(subagent, "agent_loop", side_effect=complete):
            result = subagent.run_subagent_task("inspect this", context=context)

        self.assertEqual(result, "done")
        self.assertIs(calls[0]["context"], context)

    def test_structured_leaf_isolates_context_and_system(self):
        original_system = config.SYSTEM
        calls = []

        def complete(messages, **kwargs):
            calls.append(kwargs)
            return self._complete(messages, **kwargs)

        with patch.object(subagent, "agent_loop", side_effect=complete):
            first = subagent.execute_subagent_task(
                "inspect one",
                kind="implementation_analysis",
                max_output_chars=321,
            )
            second = subagent.execute_subagent_task(
                "inspect two",
                kind="code_review",
                max_output_chars=321,
            )

        self.assertEqual(first.status, "success")
        self.assertEqual(second.status, "success")
        self.assertIsNot(calls[0]["context"], calls[1]["context"])
        self.assertEqual(calls[0]["context"].budget.max_tool_output_chars, 321)
        self.assertIn("implementation_analysis", calls[0]["system"])
        self.assertIn("code_review", calls[1]["system"])
        self.assertIsNotNone(calls[0]["deadline"])
        self.assertEqual(config.SYSTEM, original_system)

    def test_invalid_kind_and_tool_policy_stop_before_agent_loop(self):
        with patch.object(subagent, "agent_loop") as loop:
            invalid_kind = subagent.execute_subagent_task(
                "inspect",
                kind="unknown",
            )
            unhashable_kind = subagent.execute_subagent_task(
                "inspect",
                kind=[],
            )
            invalid_tools = subagent.execute_subagent_task(
                "inspect",
                allowed_tools={"read_file", "subagent"},
            )
            overlong = subagent.execute_subagent_task(
                "x" * (subagent.DEFAULT_MAX_TASK_CHARS + 1),
            )
            with patch.object(subagent.time, "monotonic", return_value=100.0):
                excessive_deadline = subagent.execute_subagent_task(
                    "inspect",
                    deadline=221.0,
                )

        self.assertEqual(invalid_kind.code, "invalid_task_kind")
        self.assertEqual(unhashable_kind.code, "invalid_task_kind")
        self.assertEqual(invalid_tools.code, "invalid_tool_policy")
        self.assertEqual(overlong.code, "task_input_limit")
        self.assertEqual(excessive_deadline.code, "invalid_policy")
        loop.assert_not_called()

    def test_terminal_timeout_wins_over_late_text(self):
        def finish_late(messages, **kwargs):
            kwargs["run_state"].terminal_code = "timeout"
            kwargs["run_state"].message = "late"
            kwargs["run_state"].timed_out = True
            messages.append({
                "role": "assistant",
                "content": [{"type": "text", "text": "must not escape"}],
            })
            return messages

        with patch.object(subagent, "agent_loop", side_effect=finish_late):
            result = subagent.execute_subagent_task("inspect")

        self.assertEqual(result.status, "failure")
        self.assertEqual(result.code, "timeout")
        self.assertNotIn("must not escape", result.output)

    def test_subagent_clears_inherited_memory_context_and_runtime(self):
        context = ConversationContext()
        context.set_memory_context("must not reach the leaf")
        observed = {}

        def complete(messages, **kwargs):
            observed["runtime"] = current_memory_runtime()
            view = kwargs["context"].build_request(kwargs["system"], messages)
            observed["request"] = str(view.messages)
            return self._complete(messages, **kwargs)

        store = MemoryStore(config.WORKDIR / ".sanchex-test-memory")
        with (
            memory_runtime(store, "main-session") as outer_runtime,
            patch.object(subagent, "agent_loop", side_effect=complete),
        ):
            result = subagent.execute_subagent_task("inspect", context=context)
            restored = current_memory_runtime()

        self.assertEqual(result.status, "success")
        self.assertIsNone(observed["runtime"])
        self.assertNotIn(MEMORY_CONTEXT_MARKER, observed["request"])
        self.assertNotIn("must not reach the leaf", observed["request"])
        self.assertIs(restored, outer_runtime)
        restored_view = context.build_request(
            "system",
            [{"role": "user", "content": "main resumes"}],
        )
        self.assertIn(MEMORY_CONTEXT_MARKER, str(restored_view.messages))
        self.assertIn("must not reach the leaf", str(restored_view.messages))
        self.assertTrue(
            {tool["name"] for tool in subagent.SUBAGENT_TOOLS}.isdisjoint(
                {"memory_propose", "memory_search"}
            )
        )


if __name__ == "__main__":
    unittest.main()
