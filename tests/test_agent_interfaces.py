import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from sanchex import config
from sanchex.agents.main.runtime import MainAgent, MainTurn
from sanchex.agents.subagent.loop import SubagentRunState, subagent_loop
from sanchex.agents.subagent.runtime import (
    Subagent,
    SubagentExecution,
    SubagentTask,
)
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

    def create(self, **kwargs):
        if not self.responses:
            raise AssertionError("fake model response queue is empty")
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, responses):
        self.messages = FakeMessages(responses)


class AgentInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.original_client = config.client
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
        hooks.HOOKS = self.original_hooks
        hooks._SETUP_COMPLETE = self.original_setup_complete

    def test_main_agent_exposes_one_turn_interface(self):
        calls = []

        def loop(messages, **kwargs):
            calls.append((messages, kwargs))
            return messages

        messages = [{"role": "user", "content": "hello"}]
        agent = MainAgent(
            tools=[{"name": "echo"}],
            handlers={"echo": lambda value: value},
            loop=loop,
        )

        result = agent.run(MainTurn(messages=messages, max_iterations=3))

        self.assertIs(result, messages)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["max_iterations"], 3)

    def test_subagent_exposes_one_task_interface(self):
        requests = []

        def executor(task, **kwargs):
            requests.append((task, kwargs))
            return SubagentExecution("success", "ok", "done")

        result = Subagent(executor=executor).run(SubagentTask(
            task="inspect imports",
            kind="code_review",
            max_iterations=4,
        ))

        self.assertEqual(result, SubagentExecution("success", "ok", "done"))
        self.assertEqual(requests[0][0], "inspect imports")
        self.assertEqual(requests[0][1]["kind"], "code_review")
        self.assertEqual(requests[0][1]["max_iterations"], 4)

    def test_subagent_loop_runs_its_own_tool_lifecycle(self):
        events = []
        hooks.HOOKS["PreToolUse"].append(lambda block: events.append("pre"))
        hooks.HOOKS["PostToolUse"].append(
            lambda block, output: events.append("post")
        )
        config.client = FakeClient([
            response([tool_block("t1", "echo", {"value": "ok"})], "tool_use"),
            response([text_block("done")], "end_turn"),
        ])
        messages = [{"role": "user", "content": "hello"}]
        run_state = SubagentRunState()

        result = subagent_loop(
            messages,
            tools=[{
                "name": "echo",
                "input_schema": {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                },
            }],
            handlers={"echo": lambda value: value},
            system="test system",
            model="test model",
            run_state=run_state,
        )

        self.assertIs(result, messages)
        self.assertEqual(events, ["pre", "post"])
        self.assertEqual(result[-1]["role"], "assistant")
        self.assertIsNone(run_state.terminal_code)

    def test_main_and_subagent_loops_do_not_import_each_other(self):
        root = Path(__file__).resolve().parents[1]
        sources = {
            "main": root / "sanchex" / "agents" / "main" / "loop.py",
            "subagent": root / "sanchex" / "agents" / "subagent" / "loop.py",
        }

        for owner, path in sources.items():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imports = {
                alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            imports.update(
                node.module or ""
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
            )
            forbidden = "subagent" if owner == "main" else "main"
            self.assertFalse(
                any(forbidden in imported for imported in imports),
                f"{owner} loop imports {forbidden}: {sorted(imports)}",
            )


if __name__ == "__main__":
    unittest.main()
