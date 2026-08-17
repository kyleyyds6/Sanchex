from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import islice

from ..config import WORKDIR


_AGENT_NAME = ContextVar("agent_name", default="MAIN")
_MCP_LOG_MAX_KEYS = 8
_MCP_LOG_KEY_MAX_CHARS = 32


@dataclass(frozen=True)
class HookBlock:
    """描述阻止工具调用的结构化 hook 决策。"""

    code: str
    message: str
    retryable: bool = False

    def __str__(self) -> str:
        return self.message


def current_agent_name() -> str:
    """返回当前上下文中活动代理的规范化名称。"""
    return _AGENT_NAME.get()


@contextmanager
def agent_context(name: str):
    """在上下文管理器作用域内临时设置活动代理名称。"""
    token = _AGENT_NAME.set(name.strip().upper() or "MAIN")
    try:
        yield
    finally:
        _AGENT_NAME.reset(token)


HOOKS = {"Setup": [], "UserPromptSubmit": [], "PreToolUse": [], "PostToolUse": [], "Stop": []}
_SETUP_COMPLETE = False


def register_hook(event: str, callback):
    """注册一个在指定生命周期事件触发时运行的回调函数。"""
    HOOKS[event].append(callback)


def trigger_hooks(event: str, *args):
    """运行事件对应的回调，并返回第一个阻止操作的结果。"""
    if event == "Setup":
        run_setup_hooks()
        return None
    for callback in HOOKS[event]:
        result = callback(*args)
        if result is not None:  # 钩子返回结果时，阻止本次工具调用。
            return result
    return None


def run_setup_hooks() -> None:
    """运行一次启动钩子；若设置失败，则留待下次调用重试。"""
    global _SETUP_COMPLETE
    if _SETUP_COMPLETE:
        return
    for callback in HOOKS["Setup"]:
        callback()
    _SETUP_COMPLETE = True


def _block_value(block, name: str, default=None):
    if isinstance(block, Mapping):
        return block.get(name, default)
    return getattr(block, name, default)


DENY_LIST = ["rm -rf /", "sudo", "shutdown", "reboot", "mkfs", "dd if="]
DESTRUCTIVE = ["rm ", "> /etc/", "chmod 777"]


def permission_hook(block):
    """拦截禁用命令，并确认破坏性操作或工作区外的访问。"""
    block_name = _block_value(block, "name", "")
    block_input = _block_value(block, "input", {})
    if not isinstance(block_input, Mapping):
        block_input = {}

    if block_name == "bash":
        command = block_input.get("command", "")
        if not isinstance(command, str):
            command = ""
        for pattern in DENY_LIST:
            if pattern in command:
                print(f"\n\033[31m[{current_agent_name()}][blocked] '{pattern}'\033[0m")
                return HookBlock("command_blocked", "Permission denied by deny list")
        for kw in DESTRUCTIVE:
            if kw in command:
                print(f"\n\033[33m[{current_agent_name()}][permission] Potentially destructive command\033[0m")
                print(f"   Tool: {block_name}({block_input})")
                choice = input("   Allow? [y/N] ").strip().lower()
                if choice not in ("y", "yes"):
                    return HookBlock("user_rejected", "Permission denied by user")
    if block_name in ("read_file", "write_file", "edit_file"):
        path = block_input.get("path", "")
        if not isinstance(path, str):
            return None
        if not (WORKDIR / path).resolve().is_relative_to(WORKDIR):
            print(f"\n\033[33m[{current_agent_name()}][permission] Access outside workspace\033[0m")
            print(f"   Tool: {block_name}({block_input})")
            choice = input("   Allow? [y/N] ").strip().lower()
            if choice not in ("y", "yes"):
                return HookBlock("user_rejected", "Permission denied by user")
    return None


def log_hook(block):
    """PreToolUse：记录每一次工具调用。"""
    block_name = _block_value(block, "name", "")
    block_input = _block_value(block, "input", {})
    if isinstance(block_name, str) and block_name.startswith("mcp__"):
        keys = (
            [
                key[:_MCP_LOG_KEY_MAX_CHARS]
                for key in islice(block_input, _MCP_LOG_MAX_KEYS)
                if isinstance(key, str)
            ]
            if isinstance(block_input, Mapping)
            else []
        )
        args_preview = f"keys={keys}"[:60]
    else:
        values = block_input.values() if isinstance(block_input, Mapping) else []
        args_preview = str(list(values)[:2])[:60]
    print(f"\033[90m[HOOK][{current_agent_name()}] {block_name}({args_preview})\033[0m")
    return None


def large_output_hook(block, output):
    """PostToolUse：在工具输出过大时发出警告。"""
    if len(str(output)) > 100000:
        block_name = _block_value(block, "name", "")
        print(f"\033[33m[HOOK][{current_agent_name()}] Large output from {block_name}: {len(str(output))} chars\033[0m")
    return None


def context_inject_hook(query: str):
    """提交用户提示时，报告当前活动工作区。"""
    print(f"\033[90m[HOOK][{current_agent_name()}] UserPromptSubmit: working in {WORKDIR}\033[0m")
    return None


def summary_hook(messages: list):
    """报告已完成会话中记录的工具结果数量。"""
    tool_count = sum(1 for m in messages
                     for b in (m.get("content") if isinstance(m.get("content"), list) else [])
                     if isinstance(b, dict) and b.get("type") == "tool_result")
    print(f"\033[90m[HOOK][{current_agent_name()}] Stop: session used {tool_count} tool calls\033[0m")
    return None


def skill_setup_hook():
    """在应用设置阶段初始化已配置的技能注册表。"""
    from ..skills.catalog import setup_skills

    for diagnostic in setup_skills():
        print(f"\033[33m[skills] {diagnostic}\033[0m")


register_hook("Setup", skill_setup_hook)
register_hook("UserPromptSubmit", context_inject_hook)
register_hook("PreToolUse", permission_hook)
register_hook("PreToolUse", log_hook)
register_hook("PostToolUse", large_output_hook)
register_hook("Stop", summary_hook)
