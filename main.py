#!/usr/bin/env python3

try:
    import readline
    readline.parse_and_bind('set bind-tty-special-chars off')
    readline.parse_and_bind('set input-meta on')
    readline.parse_and_bind('set output-meta on')
    readline.parse_and_bind('set convert-meta off')
except ImportError:
    pass

from agent import agent_loop, latest_response_text
from hooks import trigger_hooks
from tools import TOOLS, TOOL_HANDLERS


def _print_latest_response(messages: list[dict]) -> None:
    """打印最终助手文本或循环终止提示。"""
    text = latest_response_text(messages)
    if text:
        print(text)


if __name__ == "__main__":
    trigger_hooks("Setup")
    print("Enter a question, press Enter to send. Type q to quit.\n")

    history = []
    while True:
        try:
            query = input("\033[36ms04 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break
        trigger_hooks("UserPromptSubmit", query)
        history.append({"role": "user", "content": query})
        agent_loop(history, tools=TOOLS, handlers=TOOL_HANDLERS, agent_name="main")
        _print_latest_response(history)
        print()
