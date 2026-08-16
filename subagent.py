from typing import Any

from agent import agent_loop, latest_response_text
from context import ConversationContext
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
    text = latest_response_text(messages)
    return text if text is not None else "(subagent returned no textual response)"


def run_subagent_task(
    task: str,
    *,
    context: ConversationContext | None = None,
) -> str:
    """运行不可递归的子代理；上下文仅在调用方显式传入时启用。"""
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
        context=context,
    )
    return _text_response(messages)
