import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

import hooks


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


if __name__ == "__main__":
    unittest.main()
