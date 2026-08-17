# Error Handling

## Current Error Model

Sanchex does not define a custom exception hierarchy or an API error envelope.
Tool-facing failures are usually plain text returned to the model as tool
results. Preserve the existing prefix and caller-visible shape when extending
an established handler.

| Boundary | Current behavior | Source |
| --- | --- | --- |
| `run_read`, `run_write`, `run_edit`, `run_glob` | Catch `Exception` and return `Error: <message>`. | `sanchex.tools.filesystem` |
| `run_bash` timeout | Catch `subprocess.TimeoutExpired` and return `Error: Timeout (120s)`. | `sanchex.tools.shell` |
| MCP call timeout | Return `Error: Timeout (<configured-seconds>s)` without raw SDK details; both ReAct loops recognize any positive finite numeric seconds. | `sanchex.mcp.runtime`; both loop modules |
| MCP SDK/error result | Return a bounded redacted `Error: MCP ...` string; never expose transport exceptions, headers, env, arguments, or binary bodies. | `sanchex.mcp.result` and `sanchex.mcp.runtime` |
| Shell nonzero exit | Merge stdout and stderr and return the text; there is no separate exit-code error. | `sanchex.tools.shell` |
| Unknown model-selected tool | Return structured `is_error=True` JSON with `code="unknown_tool"` and message `Tool is not registered`. | Both independent loop modules |
| Permission denial | Return `Permission denied by deny list` or `Permission denied by user` as a blocked tool result. | `sanchex.hooks.runtime` |
| Empty subagent task | Return `Error [invalid_request]: task must be a non-empty string` from the legacy text adapter. | `sanchex.agents.subagent.runtime` |
| Hook or handler exception | Convert it to the corresponding structured failure and abort later blocks in that response. | Both independent loop modules |

## Handler Rules

- For an expected tool input, filesystem, glob, or timeout failure, return the
  established `Error: ...` text so the model receives a usable tool result.
- Keep validation close to the handler that owns the input. Follow
  `tools.run_todo_write`, which validates the normalized todo shape and returns
  a specific error string for malformed data.
- Do not silently turn a successful empty result into an error. Existing tools
  use `(no output)` for an empty shell result and `(no matches)` for an empty
  glob result; callers can distinguish those from `Error:`.
- Successful `run_bash`, `run_read`, and `run_glob` text is bounded with a
  source marker before it reaches the loop; a supplied `ConversationContext`
  may apply the same bound to other successful handlers. Never apply this
  success truncator to a structured failure envelope.
- MCP handlers are synchronous adapters over a private async runtime. Expected
  startup, discovery, call, timeout, and transport failures must become bounded
  diagnostics or `Error: ...` results; they must not escape and terminate the
  CLI. Do not include raw SDK exception text in either surface.
- If introducing a typed exception or a new result envelope, document the
  changed contract and update the loop plus tests together. Do not mix a new
  exception convention into one handler only.

## Hook Blocking And Propagation

`hooks.trigger_hooks` runs callbacks in registration order and treats the first
non-`None` result as a blocker. Each agent loop converts that value into a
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
- Treating every string that begins with `Error: Timeout (` as retryable without
  validating a positive finite numeric seconds value.
- Returning an MCP SDK exception or remote binary payload verbatim.

## ReAct Execution Contract

### 1. Scope / Trigger

This contract applies whenever either independent agent loop dispatches
model-selected tool blocks. It records their shared wire-level failure and
audit behavior so future tools do not fall back to uncaught exceptions or
ambiguous plain text. The contract is shared; lifecycle implementation is not.

### 2. Signatures

```python
def agent_loop(  # main compatibility entry
    messages: list[dict],
    *,
    tools: list[dict],
    handlers: Mapping[str, Callable[..., str]],
    system: str | None = None,
    model: str | None = None,
    max_tokens: int = 8000,
    agent_name: str = "main",
    max_iterations: int = 20,
    audit_log: list[dict] | None = None,
    context: ConversationContext | None = None,
) -> list[dict]: ...

def subagent_loop(..., run_state: SubagentRunState | None = None) -> list[dict]: ...
```

`hooks.HookBlock(code, message, retryable=False)` is the structured Pre-hook
decision. `agent.latest_response_text(messages)` returns the latest assistant
text or the bounded message from a terminal `loop_limit` event.

### 3. Contracts

For a failure tied to a real tool block, `tool_result.content` is compact JSON
with these fields: `status="error"`, `code`, `tool`, `tool_use_id`, bounded
`message` (at most 1000 characters, retaining a final `...` on truncation),
`retryable`, and `iteration`. The outer result sets `is_error=True`.

The stable codes are `unknown_tool`, `handler_missing`, `invalid_params`,
`command_blocked`, `user_rejected`, `hook_blocked`, `pre_hook_error`,
`post_hook_error`, `handler_exception`, `tool_error`, `timeout`,
`duplicate_call`, and `batch_aborted`. Aborted results additionally carry
`cause_tool_use_id` and `cause_code`. A model-request limit is represented by a
user text event with `code="loop_limit"`, `iteration`, and `max_iterations`
because no real tool ID exists.

`audit_log` is optional. When supplied, every executed or aborted tool call
appends bounded metadata (`agent`, `iteration`, `batch_index`, `tool`, ID,
phases, decision, code, retryability, and `output_size`) without arguments,
prompts, exception text, or output bodies. Pre-execution and aborted records
use `output_size=0`.

### 4. Validation & Error Matrix

| Condition | Result code | Handler/next hook | Retryability |
| --- | --- | --- | --- |
| Missing schema | `unknown_tool` | none | false |
| Missing handler | `handler_missing` | none | false |
| Non-object/invalid/unknown input | `invalid_params` | no Pre hook | false |
| Deny-list | `command_blocked` | no handler | false |
| User declines | `user_rejected` | no handler | false |
| String blocker | `hook_blocked` | no handler | false |
| Custom `HookBlock(..., True)` | its `code` | no handler | true, once |
| Pre/Post/handler exception | corresponding code | batch abort | false |
| `Error: Timeout (<positive finite number>s)` | `timeout` | Post hook already ran | true, once |
| Other leading `Error:` | `tool_error` | Post hook already ran | false |
| Reused ID/fingerprint | `duplicate_call` | no handler | false |
| Later block after any failure | `batch_aborted` | no validation/hooks | false |

An identical semantic call is allowed only once after a retryable first result;
the second attempt reports `retryable=false` regardless of its outcome because
the fingerprint is then closed. The same `tool_use_id` is always rejected within one loop invocation. Invalid
`max_iterations` values, including booleans, raise `ValueError` before setup or
the first model request.

The timeout grammar intentionally accepts both the built-in
`Error: Timeout (120s)` and configured MCP values such as
`Error: Timeout (2.5s)`. Zero, negative, non-finite, malformed, or suffixed
variants remain ordinary `tool_error` results.

### 5. Good / Base / Bad Cases

- Good: a valid object reaches both hooks and the handler; raw handler text is
  returned when context is disabled, or a bounded success view is returned
  when context is enabled; the audit phase list ends in `returned`.
- Base: a timeout returns structured JSON, permits one new-ID retry, and then
  closes that semantic fingerprint.
- Bad: a failed first block still executes a later block, leaks an exception
  message, or emits a result without `is_error=True`.

### 6. Tests Required

- Use a fake `messages.create` client and assert request count never exceeds
  `max_iterations`.
- Assert every assistant `tool_use` ID receives one result, including every
  `batch_aborted` remainder, and no remainder enters hooks or handlers.
- Parse failure JSON and assert codes, bounded messages, retry flags, causal
  IDs, and redaction of input/output/exception text.
- Cover attribute-style and mapping-style blocks, malformed non-string IDs,
  top-level non-object input, custom retryable blockers, and Post-hook return
  compatibility.
- Save and restore `config.client`, prompt/model globals, hook lists, and setup
  state in every test fixture.

### 7. Wrong vs Correct

#### Wrong

```python
output = handler(**block.input)
return {"type": "tool_result", "tool_use_id": block.id, "content": output}
```

This lets malformed input and handler exceptions escape, executes later calls
after a failure, and gives the model no machine-readable recovery signal.

#### Correct

```python
result, failure = state.execute_batch(tool_blocks, iteration)
messages.append({"role": "user", "content": result})
```

The execution state validates before hooks, catches each failure into the
uniform envelope, aborts the rest of the batch, and appends one result per
model-selected ID.

## Subtask And Deadline Errors

`AgentRunState` and `SubagentRunState` are separate caller-owned terminal
metadata with `terminal_code`, bounded `message`, `iteration`, and `timed_out`.
Neither replaces its loop's message-list return. A finite monotonic `deadline`
is checked before and after
request construction, model calls, and handler/hook boundaries. Timeout wins
over any assistant text returned after the deadline.

Orchestration rejection uses aggregate `status="policy_rejected"` with stable
codes such as `invalid_request`, `task_limit`, `task_input_limit`,
`invalid_task_kind`, `invalid_tool_policy`, and `recursion_limit`. Leaf records
preserve `timeout`, `loop_limit`, `tool_error`, `command_blocked`, and
`user_rejected` diagnoses. `chain_blocked` is the only orchestration skip code;
`batch_aborted` remains reserved for later tool blocks in one model response.

Error messages are at most 1,000 characters. Validation and recursion failures
must occur before registry/context creation or a model request. Test deadline
behavior with a fake monotonic clock, including the window after
`context.build_request`, rather than sleeping.
