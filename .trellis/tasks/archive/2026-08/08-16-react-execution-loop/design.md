# ReAct Execution Loop Design

## Architecture

`agent.agent_loop` remains the deep module interface and the only reusable entry point for a complete run. Its implementation will hide schema validation, duplicate state, error encoding, fail-fast batch handling, iteration accounting, and audit construction behind two new optional keyword parameters:

```python
def agent_loop(
    messages,
    *,
    tools,
    handlers,
    system=None,
    model=None,
    max_tokens=8000,
    agent_name="main",
    max_iterations=20,
    audit_log=None,
) -> list[dict[str, Any]]:
    ...
```

No separate public executor interface is introduced. There is one production implementation and one fake model adapter in tests, so an additional public abstraction would be shallow. Private helpers and immutable internal result records may live in `agent.py`; callers and tests exercise them through `agent_loop`.

`hooks.py` will expose a small structured blocker value for built-in permission decisions while retaining compatibility with custom hooks that return strings. `main.py` and `subagent.py` remain adapters over the loop and only gain terminal-event extraction needed for `loop_limit`.

## Error Contract

The internal failure record serializes to this model-facing object:

```json
{
  "status": "error",
  "code": "invalid_params",
  "tool": "read_file",
  "tool_use_id": "toolu_123",
  "message": "Missing required argument: path",
  "retryable": false,
  "iteration": 1
}
```

`batch_aborted` additionally carries `cause_tool_use_id` and `cause_code`. Messages are capped before serialization. Raw parameters, prompts, exception text, environment data, and output bodies are excluded.

Define `MAX_ERROR_MESSAGE_CHARS = 1000`. A longer message becomes its first 997 characters plus `...`, so the serialized field has a deterministic maximum length. Handler exception messages are never copied into this field.

Tool failures use:

```python
{
    "type": "tool_result",
    "tool_use_id": block.id,
    "content": compact_json,
    "is_error": True,
}
```

Successful tool results retain the existing outer keys and raw string content. They need not set `is_error=False`.

Stable error codes are:

```text
unknown_tool, handler_missing, invalid_params,
command_blocked, user_rejected, hook_blocked,
pre_hook_error, post_hook_error,
handler_exception, tool_error, timeout,
duplicate_call, batch_aborted, loop_limit
```

`timeout` is retryable by default in the MVP. Built-in `HookBlock` values and legacy string blockers default to `retryable=False`; a custom `HookBlock` may explicitly set `retryable=True` when its owner knows that retrying is safe. Every other failure defaults to `retryable=False`. Corrected parameters naturally produce a new semantic fingerprint, so an identical invalid call does not need retry permission.

## Tool Batch Data Flow

For each model request:

1. Check the iteration budget, increment the model-request counter, call the model, and append the complete assistant response.
2. If the response is final, preserve the current Stop hook behavior and return unless the hook forces another iteration.
3. Extract tool-use blocks in response order.
4. For each block, reject reused IDs, canonicalize input, evaluate semantic duplicate state, then resolve and validate the schema and handler. This makes a second identical non-retryable invalid call a `duplicate_call`. A missing schema always yields `unknown_tool`; only a present schema with no matching handler yields `handler_missing`.
5. Run `PreToolUse`. A built-in structured blocker maps directly to its code; a legacy string becomes `hook_blocked`; an exception becomes `pre_hook_error`.
6. Invoke the handler. Catch exceptions without exposing their message. Run `PostToolUse` only after a handler returns; preserve the current behavior of ignoring its normal non-`None` return value. A Post exception becomes non-retryable `post_hook_error` because side effects may already have occurred.
7. Classify exact-prefix legacy `Error:` outputs after Post hook processing. Timeout is the only retryable legacy result.
8. Append the result and audit record. On the first failure, stop dispatching and synthesize `batch_aborted` results plus audit records for all remaining tool-use blocks.
9. Append one user message containing the complete result list and continue to the next model request.

Text blocks coexisting with tool-use blocks remain in the assistant message and are not treated as calls.

## Parameter Validation

Build `schema_by_name` once per loop invocation. A private recursive validator supports the schema subset currently used by `tools.py`:

- object and required properties;
- rejection of properties absent from `properties`;
- string, integer, number, boolean, array, object, and null types;
- array `items` validation;
- enum membership.

Validation messages identify the field and expected shape without echoing the submitted value. The top-level tool input must be a mapping even when a malformed or minimal schema omits its type. JSON canonicalization happens before schema validation so all JSON-serializable outcomes participate in semantic duplicate tracking. Non-serializable input becomes `invalid_params` and cannot create a semantic fingerprint.

## Duplicate State

Duplicate state is local to one `agent_loop` call so separate CLI submissions and subagent runs do not share idempotency state.

- Add every returned tool-use ID, including failed and batch-aborted IDs, to `seen_ids` because it has received a protocol result.
- Track semantic attempts only for calls that reached duplicate evaluation and were not batch-aborted.
- A first retryable failure leaves one retry available.
- The allowed retry closes the fingerprint regardless of its result.
- The second attempt reports `retryable=False` even when it returns the same
  retryable error, because no third attempt is permitted.
- A first success or non-retryable failure closes the fingerprint immediately.
- Duplicate rejection is itself a batch failure.

## Iteration Limit

Validate `max_iterations` before setup or the first model call with `isinstance(value, int) and not isinstance(value, bool) and value > 0`; otherwise raise `ValueError("max_iterations must be a positive integer")`. Before each request, if the count is exhausted, append a valid user text block whose compact JSON `loop_limit` event includes `iteration` and `max_iterations`, append a terminal audit record when a sink exists, and return without another API call.

The terminal event is not a `tool_result`; there is no legitimate ID to attach. Add `agent.latest_response_text(messages) -> str | None` as the shared extraction interface: it joins text from a normal final assistant response, or parses a final user dictionary text block and returns the bounded `message` only when it is a `loop_limit` event. `main.py` uses a small testable print adapter over this helper; `subagent._text_response` delegates to it before applying its existing fallback. This keeps future history valid and avoids a fabricated tool-result pair.

## Hook Compatibility

Add an immutable `HookBlock` value with `code`, `message`, and `retryable: bool = False`. Built-in `permission_hook` returns:

- `HookBlock("command_blocked", "Permission denied by deny list")`;
- `HookBlock("user_rejected", "Permission denied by user")`.

`str(HookBlock)` returns its message so existing callers remain readable. `trigger_hooks` keeps registration order and first non-`None` behavior. Custom string blockers remain accepted. Setup semantics are unchanged; model transport and Setup retry policy remain outside this task.

## Audit Contract

Each record is a bounded dictionary:

```python
{
    "agent": "MAIN",
    "iteration": 1,
    "batch_index": 0,
    "tool": "read_file",
    "tool_use_id": "toolu_123",
    "phases": ["identified", "validated", "authorized", "executed", "post_hook", "returned"],
    "decision": "allowed",
    "code": "ok",
    "retryable": False,
    "output_size": 128,
}
```

Failure records contain the phases completed before failure. Aborted records use `decision="aborted"` and do not claim validation or execution. No audit record stores input values, model text, output text, or raw exceptions. String metadata fields (`agent`, `tool`, `tool_use_id`, `decision`, and `code`) are capped at 256 characters with the same deterministic `...` suffix rule; the original tool-result ID remains unchanged outside the audit sink.

Set `output_size=0` whenever the handler did not return, including registration/validation/Pre-hook failures, handler exceptions, and `batch_aborted`. Successful, legacy-error, and Post-hook-error records use the bounded `len(str(handler_output))`. A terminal loop-limit record has no tool identity and uses `output_size=0`.

## Compatibility And Migration

- Existing callers may omit both new parameters and still receive the original mutable message list.
- Main and subagent tool registries remain injected; the restricted subagent set still excludes recursive delegation.
- Normal success output stays text, limiting model-context and escaping changes.
- Existing custom string blockers and `Error:` handler results remain accepted through compatibility adapters.
- No persisted data migration is required.

## Risks And Mitigations

- A Post hook error occurs after possible side effects. Mark it non-retryable and abort the batch rather than inviting duplicate execution.
- String-prefix error adaptation is intentionally narrow. Match only a leading `Error:` and retain focused tests.
- Fail-fast batches may skip independent later calls. This is an explicit product decision; every skipped ID receives `batch_aborted` so the model can reissue safe work in the next round.
- Message history mixes SDK response objects and request dictionaries today. Use only SDK-supported request block shapes for synthesized events.
- Audit consumers could mutate their list while the loop runs. The synchronous runtime makes this caller-owned behavior; the loop only appends fresh dictionaries.

## Rollback

The change has no persisted state. Rollback restores the prior `agent.py` loop, permission hook return strings, adapter extraction, and new tests together. No data cleanup or migration is needed.
