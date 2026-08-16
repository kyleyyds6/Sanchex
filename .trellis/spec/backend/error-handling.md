# Error Handling

## Current Error Model

Sanchex does not define a custom exception hierarchy or an API error envelope.
Tool-facing failures are usually plain text returned to the model as tool
results. Preserve the existing prefix and caller-visible shape when extending
an established handler.

| Boundary | Current behavior | Source |
| --- | --- | --- |
| `run_read`, `run_write`, `run_edit`, `run_glob` | Catch `Exception` and return `Error: <message>`. | `tools.py`, `run_read` through `run_glob` |
| `run_bash` timeout | Catch `subprocess.TimeoutExpired` and return `Error: Timeout (120s)`. | `tools.py`, `run_bash` |
| Shell nonzero exit | Merge stdout and stderr and return the text; there is no separate exit-code error. | `tools.py`, `run_bash` |
| Unknown model-selected tool | Return `Unknown: <name>` from the loop. | `agent.py`, `_agent_loop` |
| Permission denial | Return `Permission denied by deny list` or `Permission denied by user` as a blocked tool result. | `hooks.py`, `permission_hook` |
| Empty subagent task | Return `Error: task must be a non-empty string`. | `subagent.py`, `run_subagent_task` |
| Hook or handler exception | No shared catch boundary; the exception can stop the loop. | `agent.py`, `_agent_loop`; `hooks.py`, `trigger_hooks` |

## Handler Rules

- For an expected tool input, filesystem, glob, or timeout failure, return the
  established `Error: ...` text so the model receives a usable tool result.
- Keep validation close to the handler that owns the input. Follow
  `tools.run_todo_write`, which validates the normalized todo shape and returns
  a specific error string for malformed data.
- Do not silently turn a successful empty result into an error. Existing tools
  use `(no output)` for an empty shell result and `(no matches)` for an empty
  glob result; callers can distinguish those from `Error:`.
- If introducing a typed exception or a new result envelope, document the
  changed contract and update the loop plus tests together. Do not mix a new
  exception convention into one handler only.

## Hook Blocking And Propagation

`hooks.trigger_hooks` runs callbacks in registration order and treats the first
non-`None` result as a blocker. `agent._agent_loop` converts that value into a
`tool_result` and skips the handler. A permission callback should therefore
return a concise user/model-facing reason, not raise for an ordinary denial.

The current permission boundary is in `PreToolUse`, not inside every tool
implementation. Direct calls to `run_bash`, `run_read`, `run_write`, or
`run_edit` bypass that policy. Code that calls handlers outside the loop must
perform an equivalent, deliberate safety check; do not describe hook coverage
as a property of the handler itself.

## Safety-Sensitive Boundaries

- `run_bash` uses `subprocess.run(..., shell=True, cwd=WORKDIR, timeout=120)`.
  `permission_hook` applies simple substring deny/destructive checks before the
  call. Those checks are policy filters, not a shell parser.
- File tools resolve paths under `WORKDIR`; workspace-outside confirmation is
  currently enforced by `permission_hook`, while `run_glob` also filters its
  resolved matches.
- `run_edit` replaces the first exact match and reports a missing match as an
  error. Do not assume duplicate-match detection or atomic writes exist.

These are current limitations and review risks, not guarantees of complete
sandboxing. A security hardening task must change the execution layer and add
tests rather than merely rewording this document.

## Common Mistakes

- Raising a new exception for an ordinary handler failure and leaving the model
  with no tool result.
- Returning a differently capitalized or structured error string that breaks
  existing model-facing behavior.
- Calling a file or shell handler directly and assuming `PreToolUse` ran.
- Treating a nonzero shell command as separately represented when only merged
  output is returned.
- Catching all exceptions around the entire agent loop without deciding how
  message history, hooks, and retries should behave.
