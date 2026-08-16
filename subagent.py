from typing import Any

from agent import agent_loop
from tools import TOOL_HANDLERS, TOOLS


SUBAGENT_SYSTEM = (
    "You are a focused subagent. Complete only the task you were given, "
    "keep the work self-contained, and return a concise result."
)

# 子代理不能再创建子代理，以限制委派深度并防止意外的递归工具调用。
SUBAGENT_TOOLS = [tool for tool in TOOLS if tool["name"] != "subagent"]
SUBAGENT_HANDLERS = {
    name: handler for name, handler in TOOL_HANDLERS.items() if name != "subagent"
}


def _text_response(messages: list[dict[str, Any]]) -> str:
    """从消息历史中提取最新的助手文本块。"""
    for message in reversed(messages):
        if message.get("role") != "assistant":
            continue
        text_blocks = [
            block.text
            for block in message.get("content", [])
            if getattr(block, "type", None) == "text"
        ]
        if text_blocks:
            return "\n".join(text_blocks)
    return "(subagent returned no textual response)"


def run_subagent_task(task: str) -> str:
    """运行一个不可递归的子代理任务，并返回其文本响应。"""
    task = task.strip()
    if not task:
        return "Error: task must be a non-empty string"

    messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
    agent_loop(
        messages,
        tools=SUBAGENT_TOOLS,
        handlers=SUBAGENT_HANDLERS,
        system=SUBAGENT_SYSTEM,
        agent_name="subagent",
    )
    return _text_response(messages)
