import importlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sanchex import config
from sanchex.hooks import runtime as hooks


MAIN_LOOP = importlib.import_module("sanchex.agents.main.loop")
SUBAGENT_LOOP = importlib.import_module("sanchex.agents.subagent.loop")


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


class IndependentLoopContractTests(unittest.TestCase):
    ECHO_TOOLS = [{
        "name": "echo",
        "input_schema": {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
        },
    }]
    VARIANTS = (
        ("main", MAIN_LOOP, MAIN_LOOP.agent_loop, MAIN_LOOP.AgentRunState),
        (
            "subagent",
            SUBAGENT_LOOP,
            SUBAGENT_LOOP.subagent_loop,
            SUBAGENT_LOOP.SubagentRunState,
        ),
    )

    def setUp(self):
        self.original_client = config.client
        self.original_hooks = hooks.HOOKS
        self.original_setup_complete = hooks._SETUP_COMPLETE
        self._reset_hooks()

    def tearDown(self):
        config.client = self.original_client
        hooks.HOOKS = self.original_hooks
        hooks._SETUP_COMPLETE = self.original_setup_complete

    @staticmethod
    def _reset_hooks():
        hooks.HOOKS = {
            "Setup": [],
            "UserPromptSubmit": [],
            "PreToolUse": [],
            "PostToolUse": [],
            "Stop": [],
        }
        hooks._SETUP_COMPLETE = True

    @staticmethod
    def _result_blocks(messages):
        return [
            block
            for message in messages
            if message.get("role") == "user"
            and isinstance(message.get("content"), list)
            for block in message["content"]
            if isinstance(block, dict) and block.get("type") == "tool_result"
        ]

    def _run(self, loop, responses, **kwargs):
        fake = FakeClient(responses)
        config.client = fake
        messages = [{"role": "user", "content": "hello"}]
        result = loop(
            messages,
            tools=self.ECHO_TOOLS,
            handlers={"echo": lambda value: value},
            system="contract system",
            model="contract model",
            **kwargs,
        )
        self.assertIs(result, messages)
        return fake, messages

    def test_failed_batch_contract_matches(self):
        for name, _module, loop, _state_type in self.VARIANTS:
            with self.subTest(loop=name):
                self._reset_hooks()
                fake, messages = self._run(loop, [
                    response([
                        tool_block("bad", "missing", {}),
                        tool_block("later", "echo", {"value": "later"}),
                    ], "tool_use"),
                    response([text_block("done")], "end_turn"),
                ])

                results = self._result_blocks(messages)
                first = json.loads(results[0]["content"])
                second = json.loads(results[1]["content"])
                self.assertEqual(len(fake.messages.calls), 2)
                self.assertEqual(first["code"], "unknown_tool")
                self.assertEqual(second["code"], "batch_aborted")
                self.assertEqual(second["cause_tool_use_id"], "bad")

    def test_deadline_and_iteration_limit_contract_match(self):
        for name, module, loop, state_type in self.VARIANTS:
            with self.subTest(loop=name, boundary="deadline"):
                self._reset_hooks()
                state = state_type()
                with patch.object(module.time, "monotonic", return_value=10.0):
                    fake, messages = self._run(
                        loop,
                        [],
                        deadline=9.0,
                        run_state=state,
                    )
                self.assertEqual(fake.messages.calls, [])
                self.assertTrue(state.timed_out)
                self.assertEqual(state.terminal_code, "timeout")
                self.assertEqual(
                    module.latest_response_text(messages),
                    "Maximum execution time reached",
                )

            with self.subTest(loop=name, boundary="iteration_limit"):
                self._reset_hooks()
                fake, messages = self._run(loop, [
                    response([tool_block("t1", "echo", {"value": "x"})], "tool_use"),
                ], max_iterations=1)
                terminal = json.loads(messages[-1]["content"][0]["text"])
                self.assertEqual(len(fake.messages.calls), 1)
                self.assertEqual(terminal["code"], "loop_limit")
                self.assertEqual(terminal["max_iterations"], 1)

    def test_stop_hook_message_shape_matches(self):
        for name, _module, loop, _state_type in self.VARIANTS:
            with self.subTest(loop=name):
                self._reset_hooks()
                calls = []

                def force_once(messages):
                    calls.append(messages)
                    return "continue once" if len(calls) == 1 else None

                hooks.HOOKS["Stop"].append(force_once)
                fake, messages = self._run(loop, [
                    response([text_block("first")], "end_turn"),
                    response([text_block("done")], "end_turn"),
                ])

                self.assertEqual(len(fake.messages.calls), 2)
                self.assertEqual(len(calls), 2)
                self.assertIn(
                    {"role": "user", "content": "continue once"},
                    messages,
                )
