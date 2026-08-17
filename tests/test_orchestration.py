import json
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from sanchex.agents.subagent.runtime import SubagentExecution
from sanchex.orchestration import runtime as orchestration
from sanchex.sessions import store as session_store


def task(task_id, text=None, kind="research"):
    return orchestration.SubtaskSpec(
        task_id=task_id,
        task=text or f"inspect {task_id}",
        kind=kind,
    )


def success(output="done"):
    return SubagentExecution("success", "ok", output)


def failure(code="tool_error", output="failed"):
    return SubagentExecution("failure", code, output)


class OrchestrationTests(unittest.TestCase):
    def test_public_records_are_frozen_and_policy_defaults_are_bounded(self):
        spec = task("one")
        policy = orchestration.OrchestrationPolicy()

        with self.assertRaises(FrozenInstanceError):
            spec.task_id = "changed"
        with self.assertRaises(FrozenInstanceError):
            policy.max_tasks = 7

        self.assertEqual(policy.allowed_tools, orchestration.DEFAULT_ALLOWED_TOOLS)
        self.assertEqual(policy.max_depth, 1)
        self.assertEqual(policy.max_iterations, 20)
        self.assertEqual(policy.timeout_seconds, 120)
        self.assertEqual(policy.max_tasks, 6)
        self.assertEqual(policy.max_concurrency, 1)
        self.assertEqual(policy.max_task_chars, 12_000)
        self.assertEqual(policy.max_output_chars, 12_000)

    def test_invalid_policy_is_rejected_at_construction(self):
        invalid_policies = [
            {"max_depth": 2},
            {"max_iterations": 21},
            {"timeout_seconds": 121},
            {"max_tasks": 7},
            {"max_concurrency": 2},
            {"max_task_chars": 12_001},
            {"max_output_chars": 12_001},
            {"allowed_tools": {"write_file"}},
            {"allowed_tools": {"unknown"}},
        ]
        for kwargs in invalid_policies:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(orchestration.OrchestrationError):
                    orchestration.OrchestrationPolicy(**kwargs)

    def test_request_validation_happens_before_leaf_execution(self):
        cases = [
            ("unknown", [task("one")], None, "invalid_request"),
            ("single", [], None, "invalid_request"),
            ("single", [task("one"), task("two")], None, "invalid_request"),
            ("parallel", [task("same"), task("same")], None, "invalid_request"),
            ("single", [task("one", kind="unknown")], None, "invalid_task_kind"),
            (
                "single",
                [task("one", text="x" * 11)],
                orchestration.OrchestrationPolicy(max_task_chars=10),
                "task_input_limit",
            ),
            (
                "parallel",
                [task("one"), task("two")],
                orchestration.OrchestrationPolicy(max_tasks=1),
                "task_limit",
            ),
        ]
        with patch.object(orchestration, "execute_subagent_task") as runner:
            for mode, tasks, policy, code in cases:
                with self.subTest(mode=mode, code=code):
                    result = orchestration.orchestrate_subtasks(
                        mode,
                        tasks,
                        policy=policy,
                    )
                    self.assertEqual(result.status, "policy_rejected")
                    self.assertEqual(result.code, code)
            runner.assert_not_called()

    def test_single_and_parallel_preserve_order_and_status(self):
        with patch.object(
            orchestration,
            "execute_subagent_task",
            return_value=success("single output"),
        ) as runner:
            single = orchestration.orchestrate_subtasks("single", [task("one")])

        self.assertEqual(single.status, "success")
        self.assertEqual(single.results[0].output, "single output")
        runner.assert_called_once()

        outcomes = [success("a"), failure(), success("c")]
        with patch.object(
            orchestration,
            "execute_subagent_task",
            side_effect=outcomes,
        ) as runner:
            parallel = orchestration.orchestrate_subtasks(
                "parallel",
                [task("a"), task("b"), task("c")],
            )

        self.assertEqual(runner.call_count, 3)
        self.assertEqual(parallel.status, "partial")
        self.assertEqual([item.task_id for item in parallel.results], ["a", "b", "c"])
        self.assertEqual(
            [call.args[0] for call in runner.call_args_list],
            ["inspect a", "inspect b", "inspect c"],
        )

    def test_parallel_runs_all_failures_and_reports_failure(self):
        with patch.object(
            orchestration,
            "execute_subagent_task",
            side_effect=[failure("tool_error"), failure("timeout")],
        ) as runner:
            result = orchestration.orchestrate_subtasks(
                "parallel",
                [task("one"), task("two")],
            )

        self.assertEqual(runner.call_count, 2)
        self.assertEqual(result.status, "failure")
        self.assertEqual(result.code, "tool_error")

    def test_chain_stops_and_marks_later_tasks_blocked(self):
        with patch.object(
            orchestration,
            "execute_subagent_task",
            side_effect=[success("first result"), failure("command_blocked")],
        ) as runner:
            result = orchestration.orchestrate_subtasks(
                "chain",
                [task("one"), task("two"), task("three"), task("four")],
            )

        self.assertEqual(runner.call_count, 2)
        self.assertEqual(result.status, "failure")
        self.assertEqual([item.status for item in result.results], [
            "success",
            "failure",
            "blocked",
            "blocked",
        ])
        for blocked in result.results[2:]:
            self.assertEqual(blocked.code, "chain_blocked")
            self.assertEqual(blocked.cause_task_id, "two")
            self.assertEqual(blocked.cause_code, "command_blocked")
            self.assertNotEqual(blocked.code, "batch_aborted")
        second_input = runner.call_args_list[1].args[0]
        self.assertIn("Previous successful subtask result", second_input)
        self.assertIn("first result", second_input)

    def test_chain_previous_output_is_bounded_before_next_leaf(self):
        large_output = "x" * 30_000
        with patch.object(
            orchestration,
            "execute_subagent_task",
            side_effect=[success(large_output), success("done")],
        ) as runner:
            result = orchestration.orchestrate_subtasks(
                "chain",
                [task("one"), task("two")],
            )

        self.assertEqual(result.status, "success")
        second_input = runner.call_args_list[1].args[0]
        self.assertLessEqual(len(second_input), orchestration.MAX_TASK_CHARS)
        self.assertIn("[truncated source=", second_input)

    def test_nested_orchestration_is_rejected_and_depth_is_restored(self):
        nested_results = []

        def run_outer(leaf_input, **kwargs):
            nested_results.append(orchestration.orchestrate_subtasks(
                "single",
                [task("nested")],
            ))
            return success()

        with patch.object(
            orchestration,
            "execute_subagent_task",
            side_effect=run_outer,
        ) as runner:
            outer = orchestration.orchestrate_subtasks("single", [task("outer")])

        self.assertEqual(outer.status, "success")
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(nested_results[0].status, "policy_rejected")
        self.assertEqual(nested_results[0].code, "recursion_limit")

        with patch.object(
            orchestration,
            "execute_subagent_task",
            return_value=success(),
        ) as runner:
            after = orchestration.orchestrate_subtasks("single", [task("after")])
        self.assertEqual(after.status, "success")
        runner.assert_called_once()

    def test_programmatic_bash_opt_in_does_not_enable_mutating_tools(self):
        policy = orchestration.OrchestrationPolicy(
            allowed_tools=orchestration.TRUSTED_ALLOWED_TOOLS
        )
        with patch.object(
            orchestration,
            "execute_subagent_task",
            return_value=success(),
        ) as runner:
            result = orchestration.orchestrate_subtasks(
                "single",
                [task("one")],
                policy=policy,
            )

        self.assertEqual(result.status, "success")
        allowed = runner.call_args.kwargs["allowed_tools"]
        self.assertIn("bash", allowed)
        self.assertTrue(allowed.isdisjoint(orchestration.FORBIDDEN_TOOLS))

    def test_aggregate_serialization_bounds_text_without_dropping_metadata(self):
        results = tuple(
            orchestration.SubtaskResult(
                task_id=f"task-{index}-" + ("i" * 200),
                kind="code_review",
                status="blocked" if index == 5 else "failure",
                code="chain_blocked" if index == 5 else "tool_error",
                output="x" * orchestration.MAX_OUTPUT_CHARS,
                retryable=index % 2 == 0,
                cause_task_id="task-4" if index == 5 else None,
                cause_code="tool_error" if index == 5 else None,
            )
            for index in range(6)
        )
        aggregate = orchestration.OrchestrationResult(
            mode="chain",
            status="failure",
            code="tool_error",
            results=results,
        )

        encoded = orchestration.serialize_orchestration_result(aggregate)
        payload = json.loads(encoded)

        self.assertLessEqual(len(encoded), orchestration.MAX_AGGREGATE_CHARS)
        self.assertEqual(len(payload["results"]), 6)
        for expected, actual in zip(results, payload["results"]):
            self.assertEqual(actual["id"], expected.task_id)
            self.assertEqual(actual["status"], expected.status)
            self.assertEqual(actual["code"], expected.code)
            self.assertEqual(actual["retryable"], expected.retryable)
            self.assertEqual(actual["cause_task_id"], expected.cause_task_id)
            self.assertEqual(actual["cause_code"], expected.cause_code)

    def test_audit_contains_only_bounded_orchestration_metadata(self):
        secret = "sensitive task body"
        audit = []
        with patch.object(
            orchestration,
            "execute_subagent_task",
            return_value=success("sensitive output body"),
        ):
            result = orchestration.orchestrate_subtasks(
                "single",
                [task("i" * 256, text=secret, kind="code_review")],
                audit_log=audit,
            )

        self.assertEqual(result.status, "success")
        encoded = json.dumps(audit)
        self.assertNotIn(secret, encoded)
        self.assertNotIn("sensitive output body", encoded)
        self.assertEqual(len(audit[-1]["task_id"]), 256)
        self.assertEqual(audit[-1]["kind"], "code_review")
        self.assertEqual(audit[-1]["mode"], "single")

    def test_orchestration_never_persists_subtask_state(self):
        with (
            patch.object(
                orchestration,
                "execute_subagent_task",
                return_value=success("in-memory only"),
            ),
            patch.object(session_store.SessionStore, "save") as save,
        ):
            result = orchestration.orchestrate_subtasks(
                "parallel",
                [task("one"), task("two")],
            )

        self.assertEqual(result.status, "success")
        save.assert_not_called()
        self.assertNotIn("SessionStore", orchestration.__dict__)

    def test_model_adapter_accepts_legacy_and_rejects_ambiguous_input(self):
        with patch.object(
            orchestration,
            "execute_subagent_task",
            return_value=success("done"),
        ):
            legacy = json.loads(orchestration.run_subagent_request(task="inspect"))
        self.assertEqual(legacy["mode"], "single")
        self.assertEqual(legacy["results"][0]["kind"], "research")

        ambiguous = json.loads(orchestration.run_subagent_request(
            task="one",
            mode="parallel",
            tasks=[{"id": "two", "task": "two", "kind": "research"}],
        ))
        self.assertEqual(ambiguous["status"], "policy_rejected")
        self.assertEqual(ambiguous["code"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
