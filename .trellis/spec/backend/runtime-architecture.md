# Runtime Architecture

## End-To-End Flow

The runtime is synchronous and uses a mutable message list as the conversation
context:

1. `main.py` calls `trigger_hooks("Setup")`, opens a one-shot or explicitly
   named session, reads a non-empty terminal query, calls
   `trigger_hooks("UserPromptSubmit", query)`, and appends a user message.
2. `main.py` invokes `agent.agent_loop` with `tools.TOOLS`,
   `tools.TOOL_HANDLERS`, and the session's `ConversationContext`.
3. `agent_loop` selects the shared `config.SYSTEM` and `config.MODEL` defaults,
   enters `hooks.agent_context`, and delegates to `_agent_loop`.
4. `_agent_loop` builds a bounded request copy when context management is
   enabled, then calls `config.client.messages.create`. A non-tool response
   triggers the `Stop` hooks and returns; a tool response is converted into
   tool-result messages in the original history and the model is called again.
5. For each tool block, `PreToolUse` runs before the handler and `PostToolUse`
   runs after it. A blocker becomes the tool-result content and the handler is
   skipped.
6. `main.py` prints text blocks from the last assistant message and atomically
   saves the bounded summary and file-operation metadata under the configured
   Sanchex runtime directory.

There is no async task, thread, queue, HTTP route, or database transaction in
this flow. Do not describe a new feature as asynchronous unless its task
explicitly changes that runtime contract.

## Shared Agent Loop

`agent.agent_loop(messages, *, tools, handlers, system=None, model=None,
max_tokens=8000, agent_name="main", max_iterations=20, audit_log=None,
context=None)` is the reusable boundary. Pass tool schemas and callables
explicitly so the loop remains independent of the CLI and can be reused by the
subagent. The loop appends assistant and tool-result messages to the supplied
list; callers own the history and should not silently replace it.

Each model response is processed synchronously in this order: identify and
deduplicate the tool block, canonicalize and validate its JSON object input,
resolve the schema and handler, run `PreToolUse`, invoke the handler, run
`PostToolUse`, and append exactly one result. The first failure in a response
causes every later block to receive a `batch_aborted` result without entering
validation, hooks, or a handler. Failure results use JSON `content` plus
`is_error=True`; successful handler text is bounded before it becomes model
visible when a context is supplied. `max_iterations` counts
model requests and is validated before setup; exhaustion appends a user text
`loop_limit` event rather than fabricating a tool result.

When a final response is forced by a `Stop` hook, the hook's returned text is
appended as a user message and the loop continues. A new hook or handler must
preserve this message-shape behavior unless the task explicitly changes the
conversation protocol.

See [Context Management](./context-management.md) for request-copy ownership,
retention priority, tool-pair atomicity, summary injection, and session storage.

## Tool Extension Contract

Adding a tool requires two synchronized edits in `tools.py`:

- an Anthropic input schema in `TOOLS`, including the exact public tool name and
  required fields; and
- a callable with the same name in `TOOL_HANDLERS`.

The handler receives the schema's named fields as keyword arguments and returns
text consumed as `tool_result.content`. An unknown name produces a structured
`tool_result` with `code="unknown_tool"` and the stable message `Tool is not
registered`; do not rely on an exception for normal schema mistakes.

Use the existing delayed import in `tools.run_subagent` when a tool needs the
subagent adapter. Importing `subagent` while `tools.py` is still building its
registries recreates the circular dependency that this boundary avoids.

The restricted adapter keeps the two registries aligned while removing the
recursive entry (the exact pattern is in `subagent.py`):

```python
SUBAGENT_TOOLS = [tool for tool in TOOLS if tool["name"] != "subagent"]
SUBAGENT_HANDLERS = {
    name: handler for name, handler in TOOL_HANDLERS.items()
    if name != "subagent"
}
```

## Hook Lifecycle And Order

`hooks.HOOKS` contains five event lists. Registration order is executable
control flow, and `trigger_hooks` returns immediately on the first non-`None`
callback result.

| Event | Current callback | Contract |
| --- | --- | --- |
| `Setup` | `skill_setup_hook` | Runs once after successful completion; a failure leaves setup retryable. |
| `UserPromptSubmit` | `context_inject_hook` | Reports the active working directory and does not block input. |
| `PreToolUse` | `permission_hook`, then `log_hook` | Permission policy runs before logging; a blocker skips the handler and later callbacks. |
| `PostToolUse` | `large_output_hook` | Warns when output exceeds the current threshold and does not alter the result. |
| `Stop` | `summary_hook` | Reports the number of tool-result blocks and may optionally force another loop iteration. |

Register callbacks through `register_hook`. Keep callbacks small, preserve their
return convention (`None` means continue), and avoid side effects that assume a
different event order. Setup state is process-wide via `_SETUP_COMPLETE`, and
`agent_context` carries the normalized agent name through a `ContextVar`.

## Skills And Configuration

`skills._scan_skills` clears `SKILL_REGISTRY`, scans sorted immediate child
directories for `SKILL.md`, parses the project's deliberately flat frontmatter,
and keeps raw manifest text. `setup_skills` then rebuilds `config.SYSTEM` with
the discovered catalog. Unknown names return an actionable `Error: unknown
skill ...` string rather than raising.

`config.py` loads `.env` at import time, sets `WORKDIR` to `Path.cwd()`, resolves
`SANCHEX_HOME` on demand, creates the Anthropic client, and requires `MODEL_ID`.
An empty `SANCHEX_HOME` means `<WORKDIR>/.sanchex`; a relative value is anchored
to `WORKDIR`. These import-time side effects are current behavior: tests and
tools that import runtime modules must provide a valid environment and must
restore any global prompt or registry they change.

## Restricted Subagents

`subagent.run_subagent_task` trims and validates a non-empty task, starts a
single user message, reuses `agent_loop` with `SUBAGENT_TOOLS` and
`SUBAGENT_HANDLERS`, and extracts the latest assistant text. Both restricted
collections omit `subagent`, so delegation is intentionally non-recursive.
Its optional `context` argument is forwarded only when a programmatic caller
explicitly supplies a separate `ConversationContext`; the default does not
inherit the main CLI session. Do not add the subagent tool back to those
collections or create a second model loop for a specialized agent.

## Global State And Concurrency

`config.SYSTEM`, `config.client`, `skills.SKILL_REGISTRY`, `hooks.HOOKS`,
`hooks._SETUP_COMPLETE`, and `state.CURRENT_TODOS` are module-level state. The
runtime is synchronous and does not provide per-agent todo namespaces or
concurrent setup isolation. New code must not imply that these values are
thread-safe or session-local without adding an explicit design and tests.
