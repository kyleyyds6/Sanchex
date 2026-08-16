import unittest
from unittest.mock import patch

import subagent
from context import ConversationContext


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
        self.assertIsNone(calls[0]["context"])
        self.assertNotIn(
            "subagent",
            {tool["name"] for tool in calls[0]["tools"]},
        )
        self.assertNotIn("subagent", calls[0]["handlers"])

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


if __name__ == "__main__":
    unittest.main()
