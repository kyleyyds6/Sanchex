import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from sanchex import app as main
from sanchex import config
from sanchex.agents.main import loop as agent
from sanchex.agents.subagent import runtime as subagent
from sanchex.context import ContextBudget, ConversationContext
from sanchex.context.conversation import SESSION_CONTEXT_MARKER
from sanchex.hooks import runtime as hooks


def tool_block(tool_id, name, inputs):
    return SimpleNamespace(type="tool_use", id=tool_id, name=name, input=inputs)


def text_block(text):
    return SimpleNamespace(type="text", text=text)


def response(content, stop_reason):
    return SimpleNamespace(content=content, stop_reason=stop_reason)


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("fake model response queue is empty")
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, responses):
        self.messages = FakeMessages(responses)


class AgentLoopTests(unittest.TestCase):
    ECHO_TOOLS = [
        {
            "name": "echo",
            "input_schema": {
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
        }
    ]

    def setUp(self):
        self.original_client = config.client
        self.original_system = config.SYSTEM
        self.original_model = config.MODEL
        self.original_hooks = hooks.HOOKS
        self.original_setup_complete = hooks._SETUP_COMPLETE
        hooks.HOOKS = {
            "Setup": [],
            "UserPromptSubmit": [],
            "PreToolUse": [],
            "PostToolUse": [],
            "Stop": [],
        }
        hooks._SETUP_COMPLETE = True

    def tearDown(self):
        config.client = self.original_client
        config.SYSTEM = self.original_system
        config.MODEL = self.original_model
        hooks.HOOKS = self.original_hooks
        hooks._SETUP_COMPLETE = self.original_setup_complete

    def run_loop(self, responses, *, tools=None, handlers=None, **kwargs):
        fake = FakeClient(responses)
        config.client = fake
        messages = [{"role": "user", "content": "hello"}]
        result = agent.agent_loop(
            messages,
            tools=tools if tools is not None else self.ECHO_TOOLS,
            handlers=handlers if handlers is not None else {"echo": lambda value: value},
            system="test system",
            model="test model",
            **kwargs,
        )
        return fake, result

    @staticmethod
    def result_blocks(messages):
        return [
            block
            for message in messages
            if message.get("role") == "user" and isinstance(message.get("content"), list)
            for block in message["content"]
            if isinstance(block, dict) and block.get("type") == "tool_result"
        ]

    @staticmethod
    def payload(result):
        return json.loads(result["content"])

    def test_success_lifecycle_and_audit(self):
        events = []
        hooks.HOOKS["PreToolUse"].append(lambda block: events.append("pre"))
        hooks.HOOKS["PostToolUse"].append(lambda block, output: events.append("post"))
        calls = []
        audit_log = []

        fake, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "ok"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": lambda value: calls.append(value) or value},
            audit_log=audit_log,
        )

        self.assertEqual(len(fake.messages.calls), 2)
        self.assertEqual(calls, ["ok"])
        self.assertEqual(events, ["pre", "post"])
        result = self.result_blocks(messages)[0]
        self.assertEqual(result["tool_use_id"], "t1")
        self.assertEqual(result["content"], "ok")
        self.assertNotIn("is_error", result)
        self.assertEqual(agent.latest_response_text(messages), "done")
        self.assertEqual(audit_log[0]["code"], "ok")
        self.assertEqual(audit_log[0]["phases"][-1], "returned")

    def test_context_bounds_tool_result_and_injects_file_event(self):
        read_tools = [{
            "name": "read_file",
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        }]
        context = ConversationContext(
            budget=ContextBudget(
                max_chars=2_000,
                max_tool_output_chars=80,
                max_summary_chars=300,
            )
        )

        fake, messages = self.run_loop(
            [
                response(
                    [tool_block("t1", "read_file", {"path": "notes.txt"})],
                    "tool_use",
                ),
                response([text_block("done")], "end_turn"),
            ],
            tools=read_tools,
            handlers={"read_file": lambda path: "start-" + ("x" * 200) + "-end"},
            context=context,
        )

        result = self.result_blocks(messages)[0]
        second_request = repr(fake.messages.calls[1]["messages"])

        self.assertLessEqual(len(result["content"]), 80)
        self.assertIn("[truncated source=read_file", result["content"])
        self.assertEqual(messages[0], {"role": "user", "content": "hello"})
        self.assertIn(SESSION_CONTEXT_MARKER, second_request)
        self.assertIn("Recent file operations", second_request)
        self.assertIn("notes.txt", second_request)
        self.assertEqual(context.file_events[0]["status"], "truncated")

    def test_context_keeps_failure_envelope_structured(self):
        context = ConversationContext(
            budget=ContextBudget(max_chars=500, max_tool_output_chars=40)
        )

        _, messages = self.run_loop(
            [
                response([tool_block("bad-1", "missing", {})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            context=context,
        )

        result = self.result_blocks(messages)[0]
        payload = self.payload(result)
        self.assertTrue(result["is_error"])
        self.assertEqual(payload["code"], "unknown_tool")
        self.assertEqual(payload["message"], "Tool is not registered")

    def test_unknown_tool_and_missing_handler_are_distinct(self):
        hooks.HOOKS["PreToolUse"].append(lambda block: self.fail("pre hook must not run"))
        _, unknown_messages = self.run_loop(
            [
                response([tool_block("t1", "missing", {})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            tools=self.ECHO_TOOLS,
            handlers={"echo": lambda value: value},
        )
        self.assertEqual(self.payload(self.result_blocks(unknown_messages)[0])["code"], "unknown_tool")

        _, missing_handler_messages = self.run_loop(
            [
                response([tool_block("t2", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            tools=self.ECHO_TOOLS,
            handlers={},
        )
        self.assertEqual(
            self.payload(self.result_blocks(missing_handler_messages)[0])["code"],
            "handler_missing",
        )

    def test_invalid_parameters_reject_before_hooks_and_handler(self):
        calls = []
        hooks.HOOKS["PreToolUse"].append(lambda block: self.fail("pre hook must not run"))
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": lambda value: calls.append(value) or value},
        )
        payload = self.payload(self.result_blocks(messages)[0])
        self.assertEqual(payload["code"], "invalid_params")
        self.assertEqual(calls, [])

    def test_permission_blocker_is_structured_and_non_retryable(self):
        calls = []
        hooks.HOOKS["PreToolUse"].append(
            lambda block: hooks.HookBlock("user_rejected", "Permission denied by user")
        )
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": lambda value: calls.append(value) or value},
        )
        result = self.result_blocks(messages)[0]
        payload = self.payload(result)
        self.assertTrue(result["is_error"])
        self.assertEqual(payload["code"], "user_rejected")
        self.assertFalse(payload["retryable"])
        self.assertEqual(calls, [])
        self.assertEqual(str(hooks.HookBlock("x", "message")), "message")

    def test_retryable_hook_block_allows_one_identical_retry(self):
        hook_calls = []
        handler_calls = []

        def retry_once(block):
            hook_calls.append(block)
            if len(hook_calls) == 1:
                return hooks.HookBlock("temporary_block", "Try again", retryable=True)
            return None

        hooks.HOOKS["PreToolUse"].append(retry_once)
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                response([tool_block("t2", "echo", {"value": "x"})], "tool_use"),
                response([tool_block("t3", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": lambda value: handler_calls.append(value) or value},
        )

        results = self.result_blocks(messages)
        self.assertTrue(self.payload(results[0])["retryable"])
        self.assertEqual(results[1]["content"], "x")
        self.assertEqual(self.payload(results[2])["code"], "duplicate_call")
        self.assertEqual(handler_calls, ["x"])

    def test_deny_list_permission_is_structured(self):
        hooks.HOOKS["PreToolUse"].append(hooks.permission_hook)
        tools = [{
            "name": "bash",
            "input_schema": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        }]
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "bash", {"command": "sudo whoami"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            tools=tools,
            handlers={"bash": lambda command: self.fail("blocked command ran")},
        )
        self.assertEqual(self.payload(self.result_blocks(messages)[0])["code"], "command_blocked")

    def test_dictionary_tool_block_works_with_default_permission_hook(self):
        hooks.HOOKS["PreToolUse"].append(hooks.permission_hook)
        dictionary_block = {
            "type": "tool_use",
            "id": "t1",
            "name": "echo",
            "input": {"value": "ok"},
        }
        _, messages = self.run_loop(
            [
                response([dictionary_block], "tool_use"),
                response([{"type": "text", "text": "done"}], "end_turn"),
            ]
        )

        self.assertEqual(self.result_blocks(messages)[0]["content"], "ok")
        self.assertEqual(agent.latest_response_text(messages), "done")

    def test_non_object_input_is_invalid_before_handler(self):
        calls = []
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", ["value", "x"])], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            tools=[{"name": "echo", "input_schema": {}}],
            handlers={"echo": lambda **kwargs: calls.append(kwargs) or "ok"},
        )

        payload = self.payload(self.result_blocks(messages)[0])
        self.assertEqual(payload["code"], "invalid_params")
        self.assertEqual(payload["message"], "Tool input must be an object")
        self.assertEqual(calls, [])

    def test_invalid_tool_id_is_not_stringified(self):
        _, messages = self.run_loop(
            [
                response([tool_block(None, "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ]
        )

        result = self.result_blocks(messages)[0]
        payload = self.payload(result)
        self.assertIsNone(result["tool_use_id"])
        self.assertIsNone(payload["tool_use_id"])
        self.assertEqual(payload["code"], "invalid_params")

    def test_handler_exception_is_safe_and_aborts_batch(self):
        calls = []
        _, messages = self.run_loop(
            [
                response([
                    tool_block("t1", "echo", {"value": "x"}),
                    tool_block("t2", "echo", {"value": "y"}),
                ], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={
                "echo": lambda value: (_ for _ in ()).throw(RuntimeError("secret-token"))
                if value == "x" else calls.append(value) or value,
            },
        )
        results = self.result_blocks(messages)
        first = self.payload(results[0])
        second = self.payload(results[1])
        self.assertEqual(first["code"], "handler_exception")
        self.assertNotIn("secret-token", results[0]["content"])
        self.assertEqual(second["code"], "batch_aborted")
        self.assertEqual(calls, [])

    def test_handler_error_prefix_maps_timeout_and_generic(self):
        timeout_calls = []

        def timeout_handler(value):
            timeout_calls.append(value)
            return agent._TIMEOUT_ERROR

        _, timeout_messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": timeout_handler},
        )
        timeout_payload = self.payload(self.result_blocks(timeout_messages)[0])
        self.assertEqual(timeout_payload["code"], "timeout")
        self.assertTrue(timeout_payload["retryable"])

        _, generic_messages = self.run_loop(
            [
                response([tool_block("t2", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": lambda value: "Error: bad input"},
        )
        generic_payload = self.payload(self.result_blocks(generic_messages)[0])
        self.assertEqual(generic_payload["code"], "tool_error")
        self.assertFalse(generic_payload["retryable"])

    def test_second_retryable_failure_closes_retry_budget(self):
        calls = []

        def timeout_handler(value):
            calls.append(value)
            return agent._TIMEOUT_ERROR

        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                response([tool_block("t2", "echo", {"value": "x"})], "tool_use"),
                response([tool_block("t3", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": timeout_handler},
        )

        results = self.result_blocks(messages)
        self.assertTrue(self.payload(results[0])["retryable"])
        self.assertFalse(self.payload(results[1])["retryable"])
        self.assertEqual(self.payload(results[2])["code"], "duplicate_call")
        self.assertEqual(calls, ["x", "x"])

    def test_fail_fast_returns_batch_aborted_for_remaining_calls(self):
        calls = []
        audit = []
        _, messages = self.run_loop(
            [
                response([
                    tool_block("bad", "missing", {}),
                    tool_block("later", "echo", {"value": "later"}),
                ], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            audit_log=audit,
            handlers={"echo": lambda value: calls.append(value) or value},
        )
        results = self.result_blocks(messages)
        self.assertEqual(self.payload(results[0])["code"], "unknown_tool")
        second_payload = self.payload(results[1])
        self.assertEqual(second_payload["code"], "batch_aborted")
        self.assertEqual(second_payload["cause_tool_use_id"], "bad")
        self.assertEqual(calls, [])
        self.assertEqual(audit[1]["output_size"], 0)

    def test_duplicate_id_is_rejected(self):
        calls = []
        _, messages = self.run_loop(
            [
                response([tool_block("same", "echo", {"value": "x"})], "tool_use"),
                response([tool_block("same", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": lambda value: calls.append(value) or value},
        )
        results = self.result_blocks(messages)
        self.assertEqual(results[0]["content"], "x")
        self.assertEqual(self.payload(results[1])["code"], "duplicate_call")
        self.assertEqual(calls, ["x"])

    def test_retryable_duplicate_allows_one_retry_then_rejects(self):
        calls = []

        def handler(value, extra):
            calls.append(value)
            return agent._TIMEOUT_ERROR if len(calls) == 1 else "ok"

        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x", "extra": 1})], "tool_use"),
                response([tool_block("t2", "echo", {"extra": 1, "value": "x"})], "tool_use"),
                response([tool_block("t3", "echo", {"value": "x", "extra": 1})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            tools=[{
                "name": "echo",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "value": {"type": "string"},
                        "extra": {"type": "integer"},
                    },
                    "required": ["value", "extra"],
                },
            }],
            handlers={"echo": handler},
        )
        results = self.result_blocks(messages)
        self.assertEqual(self.payload(results[0])["code"], "timeout")
        self.assertEqual(results[1]["content"], "ok")
        self.assertEqual(self.payload(results[2])["code"], "duplicate_call")
        self.assertEqual(calls, ["x", "x"])

    def test_configurable_timeout_is_retryable_but_malformed_timeout_is_not(self):
        calls = []

        def handler(value):
            calls.append(value)
            if value == "retry":
                return "Error: Timeout (3.5s)"
            return "Error: Timeout (nans)"

        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "retry"})], "tool_use"),
                response([tool_block("t2", "echo", {"value": "retry"})], "tool_use"),
                response([tool_block("t3", "echo", {"value": "bad"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            handlers={"echo": handler},
        )

        results = self.result_blocks(messages)
        self.assertEqual(self.payload(results[0])["code"], "timeout")
        self.assertTrue(self.payload(results[0])["retryable"])
        self.assertEqual(self.payload(results[1])["code"], "timeout")
        self.assertEqual(self.payload(results[2])["code"], "tool_error")
        self.assertFalse(self.payload(results[2])["retryable"])
        self.assertEqual(calls, ["retry", "retry", "bad"])

    def test_iteration_limit_and_terminal_adapters(self):
        fake, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                response([tool_block("t2", "echo", {"value": "y"})], "tool_use"),
            ],
            max_iterations=2,
        )
        self.assertEqual(len(fake.messages.calls), 2)
        self.assertEqual(messages[-1]["role"], "user")
        terminal_text = messages[-1]["content"][0]["text"]
        terminal_payload = json.loads(terminal_text)
        self.assertEqual(terminal_payload["code"], "loop_limit")
        self.assertEqual(terminal_payload["max_iterations"], 2)
        self.assertEqual(agent.latest_response_text(messages), "Maximum model iterations reached")

        output = io.StringIO()
        with redirect_stdout(output):
            main._print_latest_response(messages)
        self.assertIn("Maximum model iterations reached", output.getvalue())
        self.assertEqual(subagent._text_response(messages), "Maximum model iterations reached")

    def test_invalid_iteration_budget_rejected_before_model_request(self):
        fake = FakeClient([])
        config.client = fake
        for value in (True, False, 0, -1, 1.5, "2"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    agent.agent_loop(
                        [{"role": "user", "content": "hello"}],
                        tools=self.ECHO_TOOLS,
                        handlers={"echo": lambda value: value},
                        max_iterations=value,
                    )
        self.assertEqual(fake.messages.calls, [])

    def test_invalid_deadline_is_rejected_before_model_request(self):
        fake = FakeClient([])
        config.client = fake
        for value in (True, False, float("nan"), float("inf"), float("-inf"), "soon"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    agent.agent_loop(
                        [{"role": "user", "content": "hello"}],
                        tools=self.ECHO_TOOLS,
                        handlers={"echo": lambda value: value},
                        deadline=value,
                    )
        self.assertEqual(fake.messages.calls, [])

    def test_deadline_before_first_request_marks_timeout(self):
        fake = FakeClient([])
        config.client = fake
        messages = [{"role": "user", "content": "hello"}]
        run_state = agent.AgentRunState()

        with patch.object(agent.time, "monotonic", return_value=10.0):
            result = agent.agent_loop(
                messages,
                tools=self.ECHO_TOOLS,
                handlers={"echo": lambda value: value},
                deadline=9.0,
                run_state=run_state,
            )

        self.assertIs(result, messages)
        self.assertEqual(fake.messages.calls, [])
        self.assertTrue(run_state.timed_out)
        self.assertEqual(run_state.terminal_code, "timeout")
        self.assertEqual(agent.latest_response_text(messages), "Maximum execution time reached")

    def test_deadline_after_context_build_stops_before_model_request(self):
        now = [0.0]
        fake = FakeClient([])
        config.client = fake

        class ExpiringContext(ConversationContext):
            def build_request(self, system, messages):
                request = super().build_request(system, messages)
                now[0] = 2.0
                return request

        messages = [{"role": "user", "content": "hello"}]
        run_state = agent.AgentRunState()
        with patch.object(agent.time, "monotonic", side_effect=lambda: now[0]):
            agent.agent_loop(
                messages,
                tools=self.ECHO_TOOLS,
                handlers={"echo": lambda value: value},
                deadline=1.0,
                run_state=run_state,
                context=ExpiringContext(),
            )

        self.assertEqual(fake.messages.calls, [])
        self.assertTrue(run_state.timed_out)
        self.assertEqual(run_state.terminal_code, "timeout")

    def test_late_model_response_is_timeout_and_text_does_not_win(self):
        now = [0.0]

        class LateMessages:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                now[0] = 2.0
                return response([text_block("late response")], "end_turn")

        message_api = LateMessages()
        config.client = SimpleNamespace(messages=message_api)
        messages = [{"role": "user", "content": "hello"}]
        run_state = agent.AgentRunState()

        with patch.object(agent.time, "monotonic", side_effect=lambda: now[0]):
            agent.agent_loop(
                messages,
                tools=self.ECHO_TOOLS,
                handlers={"echo": lambda value: value},
                deadline=1.0,
                run_state=run_state,
            )

        self.assertEqual(len(message_api.calls), 1)
        self.assertTrue(run_state.timed_out)
        self.assertEqual(run_state.terminal_code, "timeout")
        self.assertEqual(agent.latest_response_text(messages), "Maximum execution time reached")
        self.assertNotEqual(agent.latest_response_text(messages), "late response")

    def test_deadline_after_tool_response_preserves_every_tool_id(self):
        now = [0.0]
        handler_calls = []

        class LateToolMessages:
            def __init__(self):
                self.calls = []

            def create(self, **kwargs):
                self.calls.append(kwargs)
                now[0] = 2.0
                return response([
                    tool_block("t1", "echo", {"value": "one"}),
                    tool_block("t2", "echo", {"value": "two"}),
                    tool_block("t3", "echo", {"value": "three"}),
                ], "tool_use")

        message_api = LateToolMessages()
        config.client = SimpleNamespace(messages=message_api)
        messages = [{"role": "user", "content": "hello"}]
        run_state = agent.AgentRunState()

        with patch.object(agent.time, "monotonic", side_effect=lambda: now[0]):
            agent.agent_loop(
                messages,
                tools=self.ECHO_TOOLS,
                handlers={"echo": lambda value: handler_calls.append(value) or value},
                deadline=1.0,
                run_state=run_state,
            )

        results = self.result_blocks(messages)
        self.assertEqual([item["tool_use_id"] for item in results], ["t1", "t2", "t3"])
        self.assertEqual(self.payload(results[0])["code"], "timeout")
        self.assertEqual(self.payload(results[1])["code"], "batch_aborted")
        self.assertEqual(self.payload(results[2])["code"], "batch_aborted")
        self.assertEqual(handler_calls, [])
        self.assertEqual(len(message_api.calls), 1)
        self.assertTrue(run_state.timed_out)

    def test_audit_redacts_inputs_and_truncates_error_messages(self):
        audit = []
        secret = "secret-token"
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": secret})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            audit_log=audit,
            handlers={"echo": lambda value: "Error: " + ("x" * 2000)},
        )
        result = self.result_blocks(messages)[0]
        payload = self.payload(result)
        self.assertEqual(len(payload["message"]), agent.MAX_ERROR_MESSAGE_CHARS)
        self.assertTrue(payload["message"].endswith("..."))
        audit_text = json.dumps(audit)
        self.assertNotIn(secret, audit_text)
        self.assertNotIn("xxx", audit_text)
        self.assertEqual(audit[0]["output_size"], 2007)

    def test_audit_metadata_fields_are_bounded(self):
        audit = []
        long_id = "i" * (agent.MAX_AUDIT_FIELD_CHARS + 20)
        _, messages = self.run_loop(
            [
                response([tool_block(long_id, "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ],
            audit_log=audit,
        )

        self.assertEqual(self.result_blocks(messages)[0]["tool_use_id"], long_id)
        self.assertEqual(len(audit[0]["tool_use_id"]), agent.MAX_AUDIT_FIELD_CHARS)
        self.assertTrue(audit[0]["tool_use_id"].endswith("..."))

    def test_post_hook_return_is_ignored_and_exception_is_structured(self):
        hooks.HOOKS["PostToolUse"].append(lambda block, output: "ignored blocker")
        _, messages = self.run_loop(
            [
                response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ]
        )
        self.assertEqual(self.result_blocks(messages)[0]["content"], "x")

        hooks.HOOKS["PostToolUse"] = [lambda block, output: (_ for _ in ()).throw(RuntimeError("secret"))]
        _, error_messages = self.run_loop(
            [
                response([tool_block("t2", "echo", {"value": "x"})], "tool_use"),
                response([text_block("done")], "end_turn"),
            ]
        )
        payload = self.payload(self.result_blocks(error_messages)[0])
        self.assertEqual(payload["code"], "post_hook_error")
        self.assertNotIn("secret", json.dumps(payload))


if __name__ == "__main__":
    unittest.main()
