# ReAct Runtime Analysis

## Scope And Method

The runtime, hooks, tools, callers, tests, backend specs, and installed Anthropic SDK types were inspected directly. Two independent read-only passes checked the execution design and test matrix. Product decisions were then resolved interactively and captured in `prd.md`.

## Current Runtime Evidence

- `agent.py:8-37` exposes the injected `agent_loop` interface used by both main and subagent callers.
- `agent.py:40-91` owns the synchronous model/tool loop, appends the assistant response before dispatch, and appends one user message containing all tool results.
- `agent.py:72-89` has no schema validation, duplicate detection, handler exception isolation, or structured failure adapter.
- `hooks.py:34-43` executes hooks in order and returns the first non-`None` blocker. Permission precedes logging in `hooks.py:121-125`.
- `hooks.py:56-82` distinguishes deny-list interception from interactive user rejection only through returned strings.
- `tools.py:10-101` uses text results. Expected failures commonly start with `Error:`, while successful file and shell output is arbitrary text.
- `main.py:17-35` mutates and reuses history; `subagent.py:34-48` reuses the same loop with a restricted registry.
- `tests/test_skills.py:1-75` is the only existing test module; shared globals are explicitly restored between tests.

## SDK Contract

The installed `anthropic` version is `0.122.0`; `requirements.txt` does not pin that version. Its current `ToolResultBlockParam` exposes:

```text
content: str | Iterable[Content]
is_error: bool
```

This supports a native binary error marker plus string content. It does not make an arbitrary business dictionary a valid `content` block. The selected contract therefore keeps success text unchanged and encodes detailed failure fields as a JSON string with `is_error=True`.

## Protocol Implications

- A tool failure can remain Anthropic-compatible only if its outer `tool_result` keeps the original `tool_use_id`.
- `batch_aborted` calls still require one result per assistant `tool_use`, even though their handlers never run.
- `loop_limit` has no real tool-use ID. It must be represented as a valid text event in message history, not as a fabricated `tool_result`.
- Call history may contain SDK response block objects and request dictionaries already; a dictionary text block for the terminal event fits the existing mixed representation.
- A Post hook failure occurs after a handler may have produced side effects. It must be non-retryable and clearly distinguishable from a handler that never ran.

## Validation Findings

Current schemas require only a small JSON Schema subset: object, string, integer, array, item properties, required fields, and enum. A private validator can cover this subset without adding a dependency. Integer validation must reject booleans, and unknown arguments should be rejected before Python raises `TypeError` in the handler call.

## Duplicate Model

Use loop-local state only:

- `seen_ids` rejects every reused `tool_use_id`.
- A canonical key combines tool name with `json.dumps(input, sort_keys=True, separators=(",", ":"))`.
- A retryable first result allows one identical retry. After the second attempt, the key is closed regardless of outcome.
- Successful, non-retryable, duplicate, rejected, or blocked results close the key immediately.
- `batch_aborted` results do not consume a semantic attempt because no validation, hook, or handler ran.

## Test Strategy

Use `types.SimpleNamespace` for model response and block fakes, and replace `config.client.messages.create` with a queued fake. Tests should exercise behavior through `agent_loop`, the module interface, while restoring all mutable global configuration and hook registries. Focused tests belong in `tests/test_agent.py`; permission-specific return classification may be covered there through the real registered hook with patched `input`.

## Relevant Specs

- `.trellis/spec/backend/index.md`
- `.trellis/spec/backend/directory-structure.md`
- `.trellis/spec/backend/runtime-architecture.md`
- `.trellis/spec/backend/error-handling.md`
- `.trellis/spec/backend/logging-guidelines.md`
- `.trellis/spec/backend/quality-guidelines.md`
