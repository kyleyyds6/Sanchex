# Logging Guidelines

## Current Logging Surface

The repository does not configure Python's `logging` package, log levels, a
structured sink, or a persistent log file. Operational output is produced by
ANSI-colored `print` calls in lifecycle hooks. Preserve that fact in new code;
do not claim a structured logging contract that does not exist.

## Hook Output

| Hook | Current output |
| --- | --- |
| `context_inject_hook` | Gray line identifying the active `WORKDIR` on each submitted prompt. |
| `permission_hook` | Red deny-list message or yellow confirmation prompt for potentially destructive commands and workspace-outside paths. |
| `log_hook` | Gray tool name plus a preview of the first two input values, truncated to 60 characters. |
| `large_output_hook` | Yellow warning when a tool output exceeds 100,000 characters. |
| `summary_hook` | Gray count of `tool_result` blocks at the end of a model response. |

All hook messages use `current_agent_name()`, which reads the normalized agent
name stored by `hooks.agent_context`. Keep the attribution useful for both
`main` and `subagent` calls.

## What To Log

Log bounded operational metadata that helps a person follow the synchronous
tool lifecycle: event name, agent name, tool name, workspace location, output
size warnings, and final tool-call counts. Return `None` from observational
hooks so they do not block the operation.

When adding a hook, preserve the registration order in `hooks.py`: permission
policy currently runs before `log_hook`, and `PostToolUse` warnings run after the
handler has produced its result.

## What Not To Log

- Do not print environment contents, API keys, authentication tokens, or the
  contents of `.env`.
- Do not expand the bounded preview into a full prompt, model response, file
  body, or arbitrary tool output.
- Be careful with destructive-operation diagnostics: the current permission
  hook prints `block.input` when asking for confirmation. Treat that as a
  leakage risk and do not copy or broaden it in new logging.
- Do not use ANSI output as a substitute for a machine-readable audit record;
  no such record currently exists.

## Changes To Logging

If a task introduces structured logging or configurable levels, treat it as a
runtime design change. Define the new sink and redaction contract, update all
hooks consistently, and add tests for sensitive values. A single new `print`
inside a tool is not a replacement for the existing lifecycle hooks and makes
agent attribution harder to follow.
