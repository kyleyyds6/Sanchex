import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

from sanchex.hooks import runtime as hooks


class HookLoggingTests(unittest.TestCase):
    def test_mcp_log_contains_argument_keys_but_not_values(self):
        secret = "token-that-must-not-be-logged"
        long_key = "x" * 32 + "not-in-log"
        block = SimpleNamespace(
            name="mcp__demo__search",
            input={"query": secret, "limit": 5, long_key: "hidden"},
        )
        output = io.StringIO()

        with redirect_stdout(output):
            result = hooks.log_hook(block)

        logged = output.getvalue()
        self.assertIsNone(result)
        self.assertIn("mcp__demo__search", logged)
        self.assertIn("query", logged)
        self.assertIn("limit", logged)
        self.assertNotIn(secret, logged)
        self.assertNotIn("5", logged)
        self.assertNotIn("not-in-log", logged)
        self.assertNotIn("hidden", logged)

    def test_builtin_log_preview_keeps_existing_value_behavior(self):
        output = io.StringIO()

        with redirect_stdout(output):
            hooks.log_hook({"name": "read_file", "input": {"path": "notes.txt"}})

        self.assertIn("notes.txt", output.getvalue())


class HookLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.original_hooks = {
            event: list(callbacks)
            for event, callbacks in hooks.HOOKS.items()
        }
        self.original_setup_complete = hooks._SETUP_COMPLETE

    def tearDown(self):
        for event, callbacks in self.original_hooks.items():
            hooks.HOOKS[event][:] = callbacks
        hooks._SETUP_COMPLETE = self.original_setup_complete

    def test_trigger_hooks_stops_at_first_blocker(self):
        calls = []

        def first(value):
            calls.append(("first", value))
            return None

        def blocker(value):
            calls.append(("blocker", value))
            return hooks.HookBlock("blocked", "stop")

        def skipped(value):
            calls.append(("skipped", value))

        hooks.HOOKS["PreToolUse"][:] = [first, blocker, skipped]

        result = hooks.trigger_hooks("PreToolUse", "payload")

        self.assertEqual(result, hooks.HookBlock("blocked", "stop"))
        self.assertEqual(calls, [("first", "payload"), ("blocker", "payload")])

    def test_setup_failure_remains_retryable(self):
        calls = []

        def flaky_setup():
            calls.append("setup")
            if len(calls) == 1:
                raise RuntimeError("retry")

        hooks.HOOKS["Setup"][:] = [flaky_setup]
        hooks._SETUP_COMPLETE = False

        with self.assertRaisesRegex(RuntimeError, "retry"):
            hooks.run_setup_hooks()
        self.assertFalse(hooks._SETUP_COMPLETE)

        hooks.run_setup_hooks()

        self.assertTrue(hooks._SETUP_COMPLETE)
        self.assertEqual(calls, ["setup", "setup"])

    def test_agent_context_restores_previous_name(self):
        original = hooks.current_agent_name()

        with hooks.agent_context(" child "):
            self.assertEqual(hooks.current_agent_name(), "CHILD")

        self.assertEqual(hooks.current_agent_name(), original)


if __name__ == "__main__":
    unittest.main()
