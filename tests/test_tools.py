import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import orchestration
import tools
from context import DEFAULT_TOOL_OUTPUT_CHARS


class ToolOutputBudgetTests(unittest.TestCase):
    def test_bash_output_is_bounded_after_stdout_stderr_merge(self):
        completed = SimpleNamespace(
            stdout="stdout-" + ("x" * DEFAULT_TOOL_OUTPUT_CHARS),
            stderr="-stderr",
        )

        with patch.object(tools.subprocess, "run", return_value=completed):
            output = tools.run_bash("ignored")

        self.assertLessEqual(len(output), DEFAULT_TOOL_OUTPUT_CHARS)
        self.assertIn("[truncated source=bash", output)
        self.assertTrue(output.startswith("stdout-"))
        self.assertTrue(output.endswith("-stderr"))

    def test_large_file_result_is_bounded_and_line_limit_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            target = workdir / "large.txt"
            target.write_text(("line-data\n" * 2_000), encoding="utf-8")

            with patch.object(tools, "WORKDIR", workdir):
                output = tools.run_read("large.txt")
                limited = tools.run_read("large.txt", limit=2)

        self.assertLessEqual(len(output), DEFAULT_TOOL_OUTPUT_CHARS)
        self.assertIn("[truncated source=read_file", output)
        self.assertEqual(limited, "line-data\nline-data\n... (1998 more lines)")

    def test_large_glob_result_is_bounded(self):
        matches = [f"folder/file-{index:05d}.txt" for index in range(1_000)]
        with tempfile.TemporaryDirectory() as temporary:
            workdir = Path(temporary)
            with (
                patch.object(tools, "WORKDIR", workdir),
                patch("glob.glob", return_value=matches),
            ):
                output = tools.run_glob("**/*.txt")

        self.assertLessEqual(len(output), DEFAULT_TOOL_OUTPUT_CHARS)
        self.assertIn("[truncated source=glob", output)

    def test_empty_tool_results_keep_existing_contracts(self):
        completed = SimpleNamespace(stdout="", stderr="")
        with patch.object(tools.subprocess, "run", return_value=completed):
            self.assertEqual(tools.run_bash("ignored"), "(no output)")

        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(tools, "WORKDIR", Path(temporary)):
                self.assertEqual(tools.run_glob("*.missing"), "(no matches)")

    def test_subagent_schema_preserves_legacy_and_strict_multi_task_inputs(self):
        schema = next(tool for tool in tools.TOOLS if tool["name"] == "subagent")
        input_schema = schema["input_schema"]
        properties = input_schema["properties"]

        self.assertEqual(set(properties), {"task", "mode", "tasks"})
        self.assertTrue(input_schema["additionalProperties"] is False)
        self.assertEqual(
            properties["mode"]["enum"],
            ["single", "parallel", "chain"],
        )
        item_schema = properties["tasks"]["items"]
        self.assertEqual(set(item_schema["properties"]), {"id", "task", "kind"})
        self.assertEqual(set(item_schema["required"]), {"id", "task", "kind"})
        self.assertTrue(item_schema["additionalProperties"] is False)
        serialized = json.dumps(schema)
        for forbidden in ("policy", "allowed_tools", "deadline", "max_iterations"):
            self.assertNotIn(forbidden, serialized)
        self.assertIs(tools.TOOL_HANDLERS["subagent"], tools.run_subagent)

    def test_subagent_handler_forwards_legacy_and_structured_shapes(self):
        structured = [{
            "id": "one",
            "task": "inspect",
            "kind": "code_review",
        }]
        with patch.object(
            orchestration,
            "run_subagent_request",
            return_value="bounded-json",
        ) as adapter:
            legacy = tools.run_subagent("inspect")
            modern = tools.run_subagent(mode="parallel", tasks=structured)

        self.assertEqual(legacy, "bounded-json")
        self.assertEqual(modern, "bounded-json")
        self.assertEqual(adapter.call_args_list[0].kwargs, {
            "task": "inspect",
            "mode": "single",
            "tasks": None,
        })
        self.assertEqual(adapter.call_args_list[1].kwargs, {
            "task": None,
            "mode": "parallel",
            "tasks": structured,
        })

    def test_subagent_handler_returns_structured_validation_failure(self):
        output = tools.run_subagent()
        payload = json.loads(output)

        self.assertLessEqual(len(output), orchestration.MAX_AGGREGATE_CHARS)
        self.assertEqual(payload["status"], "policy_rejected")
        self.assertEqual(payload["code"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
