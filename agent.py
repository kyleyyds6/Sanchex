from collections.abc import Callable, Mapping
from typing import Any

import config
from hooks import agent_context, run_setup_hooks, trigger_hooks


def agent_loop(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]],
    handlers: Mapping[str, Callable[..., str]],
    system: str | None = None,
    model: str | None = None,
    max_tokens: int = 8000,
    agent_name: str = "main",
) -> list[dict[str, Any]]:
    """运行代理，直到它产生非工具响应。

    通过注入工具定义和处理器，让主代理和受限子代理可以共用同一循环，
    而无需导入任一入口模块。
    """
    run_setup_hooks()
    if system is None:
        system = config.SYSTEM
    if model is None:
        model = config.MODEL

    with agent_context(agent_name):
        return _agent_loop(
            messages,
            tools=tools,
            handlers=handlers,
            system=system,
            model=model,
            max_tokens=max_tokens,
        )


def _agent_loop(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]],
    handlers: Mapping[str, Callable[..., str]],
    system: str,
    model: str,
    max_tokens: int,
) -> list[dict[str, Any]]:
    """驱动模型响应和工具调用，直到收到最终文本响应。"""
    while True:
        response = config.client.messages.create(
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            force = trigger_hooks("Stop", messages)
            if force:
                messages.append({"role": "user", "content": force})
                continue
            return messages

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue

            blocked = trigger_hooks("PreToolUse", block)
            if blocked:
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": str(blocked),
                })
                continue

            handler = handlers.get(block.name)
            output = handler(**block.input) if handler else f"Unknown: {block.name}"

            trigger_hooks("PostToolUse", block, output)
            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": output,
            })

        messages.append({"role": "user", "content": results})
