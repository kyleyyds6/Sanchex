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
| `log_hook` | Built-ins: gray tool name plus a preview of the first two input values, truncated to 60 characters. `mcp__*`: public tool name plus argument keys only, never values. |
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

For `mcp__<server>__<tool>` calls, log only the public namespaced tool name and
bounded argument-key names. External tools may receive authentication material
or arbitrary user data in values, so the normal value preview is forbidden for
that namespace.

When adding a hook, preserve the registration order in
`sanchex/hooks/runtime.py`: permission policy currently runs before `log_hook`,
and `PostToolUse` warnings run after the handler has produced its result.

## What Not To Log

- Do not print environment contents, API keys, authentication tokens, or the
  contents of `.env`.
- Do not print MCP header/env values, expanded `${NAME}` values, raw call
  arguments, SDK exception messages, or external result bodies. Configuration
  diagnostics use server IDs and fixed error categories only.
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

## In-Memory Audit Sink

The ReAct loop may receive `audit_log: list[dict] | None`. This is an optional
caller-owned memory sink, not Python logging and not persistence. When omitted,
the loop must not append, print, or create a hidden replacement sink.

Each entry contains only bounded lifecycle metadata: normalized agent name,
iteration, batch index, tool name, tool-use ID, completed phase names, decision,
stable result code, retryability, and output size. It must never contain input
arguments, prompts, exception messages, or output bodies. Calls rejected before
handler execution and `batch_aborted` calls have `output_size=0`; output size
for a returned handler result is the length of its string form. Keep audit
records separate from the existing ANSI hook output so machine-readable
consumers do not depend on terminal formatting. Each string metadata field is
capped at 256 characters with a deterministic `...` suffix; this cap does not
rewrite the tool-use ID in the actual tool result.

## Orchestration Audit Metadata

When `orchestrate_subtasks(..., audit_log=sink)` delegates a leaf, it annotates
new tool lifecycle entries with bounded `task_id`, `kind`, and `mode`, then
adds one `subtask_complete` lifecycle record containing only status/code and
those identifiers. Do not add the task body, system prompt, model messages,
tool arguments, exception text, or result output.

The sink remains caller-owned memory. It is not sent in a chain input, included
in model-facing aggregate JSON, printed as hook output, or persisted through
`SessionStore`. A blocked chain task may be represented by its structured
result without inventing tool audit events for work that did not run.
