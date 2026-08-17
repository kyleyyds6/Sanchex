import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sanchex.context.budget import DEFAULT_TOOL_OUTPUT_CHARS
from sanchex.memory import MemoryStore, memory_runtime
from sanchex.orchestration import runtime as orchestration
from sanchex.tools import registry as tools


class ToolOutputBudgetTests(unittest.TestCase):
    def test_todo_write_replaces_process_state(self):
        original = list(tools.CURRENT_TODOS)
        try:
            tools.CURRENT_TODOS[:] = [{"content": "old", "status": "pending"}]
            output = tools.run_todo_write([
                {"content": "inspect imports", "status": "in_progress"},
                {"content": "run tests", "status": "pending"},
            ])

            self.assertEqual(output, "Updated 2 tasks")
            self.assertEqual(tools.CURRENT_TODOS, [
                {"content": "inspect imports", "status": "in_progress"},
                {"content": "run tests", "status": "pending"},
            ])
        finally:
            tools.CURRENT_TODOS[:] = original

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

    def test_skill_tool_schemas_and_handlers_are_aligned(self):
        schema_by_name = {schema["name"]: schema for schema in tools.TOOLS}

        self.assertEqual(set(schema_by_name), set(tools.TOOL_HANDLERS))
        self.assertIn("list_skills", schema_by_name)
        self.assertEqual(
            set(schema_by_name["list_skills"]["input_schema"]["properties"]),
            {"query", "offset", "limit"},
        )
        list_properties = schema_by_name["list_skills"]["input_schema"]["properties"]
        self.assertEqual(list_properties["offset"]["minimum"], 0)
        self.assertEqual(list_properties["limit"]["minimum"], 1)
        self.assertEqual(list_properties["limit"]["maximum"], tools.SKILL_LIST_MAX_LIMIT)
        self.assertEqual(
            set(schema_by_name["load_skill"]["input_schema"]["properties"]),
            {"name", "offset"},
        )
        self.assertEqual(
            schema_by_name["load_skill"]["input_schema"]["properties"]["offset"]["minimum"],
            0,
        )
        self.assertIs(tools.TOOL_HANDLERS["list_skills"], tools.run_list_skills)
        self.assertIs(tools.TOOL_HANDLERS["load_skill"], tools.run_load_skill)

    def test_skill_handlers_forward_search_and_continuation(self):
        with (
            patch.object(tools, "list_skills", return_value="catalog") as catalog,
            patch.object(tools, "load_skill", return_value="instructions") as load,
        ):
            listed = tools.run_list_skills(query="review", offset=2, limit=5)
            loaded = tools.run_load_skill("review", offset=100)

        self.assertEqual(listed, "catalog")
        self.assertEqual(loaded, "instructions")
        catalog.assert_called_once_with(query="review", offset=2, limit=5)
        load.assert_called_once_with("review", offset=100)

    def test_memory_tool_surface_exposes_proposal_and_search_only(self):
        schema_by_name = {schema["name"]: schema for schema in tools.TOOLS}

        self.assertIn("memory_propose", schema_by_name)
        self.assertIn("memory_search", schema_by_name)
        for forbidden in ("memory_approve", "memory_reject", "memory_archive"):
            self.assertNotIn(forbidden, schema_by_name)
            self.assertNotIn(forbidden, tools.TOOL_HANDLERS)
        proposal = schema_by_name["memory_propose"]["input_schema"]
        search = schema_by_name["memory_search"]["input_schema"]
        self.assertEqual(
            set(proposal["properties"]),
            {"memory_type", "content", "tags", "expires_at", "conflicts_with"},
        )
        self.assertEqual(
            set(search["properties"]),
            {"query", "tags", "status", "limit"},
        )
        self.assertTrue(proposal["additionalProperties"] is False)
        self.assertTrue(search["additionalProperties"] is False)

    def test_memory_handlers_stamp_runtime_source_and_never_accept_raw_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = MemoryStore(Path(temporary))
            with memory_runtime(store, "private-session-id") as runtime:
                proposed_payload = json.loads(tools.run_memory_propose(
                    "project_fact",
                    "The project uses Python",
                    ["runtime"],
                ))
                memory_id = proposed_payload["memories"][0]["id"]
            store.approve(memory_id)
            with memory_runtime(store, "second-session-id"):
                search_payload = json.loads(tools.run_memory_search(
                    "Python",
                    ["runtime"],
                ))

            record = store.load().find(memory_id)
            self.assertEqual(proposed_payload["status"], "ok")
            self.assertEqual(search_payload["memories"][0]["id"], memory_id)
            self.assertEqual(record.source_ref, runtime.source_ref)
            self.assertNotIn("private-session-id", store.events_path.read_text())

    def test_memory_handlers_fail_closed_outside_main_runtime(self):
        proposed = json.loads(tools.run_memory_propose(
            "project_fact",
            "not persisted",
            [],
        ))
        searched = json.loads(tools.run_memory_search("anything"))

        self.assertEqual(proposed["status"], "error")
        self.assertEqual(searched["status"], "error")
        self.assertIn("outside a main-session turn", proposed["error"])


if __name__ == "__main__":
    unittest.main()
