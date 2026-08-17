# Runtime Architecture

## End-To-End Flow

The runtime is synchronous and uses a mutable message list as the conversation
context:

1. `main.py` calls `trigger_hooks("Setup")`, synchronizes the generated memory
   Markdown, and opens a one-shot or explicitly named session.
2. An exact `/memory` command is executed directly by the CLI before hooks,
   model history, or `agent_loop`. For an ordinary query, `main.py` calls
   `trigger_hooks("UserPromptSubmit", query)`, replaces the request-scoped
   relevant-memory block, and appends a user message.
3. `main.py` invokes `agent.agent_loop` with `tools.TOOLS`,
   `tools.TOOL_HANDLERS`, and the session's `ConversationContext`; the built-in
   registries include the two model-visible memory adapters.
4. `agent_loop` selects the shared `config.SYSTEM` and `config.MODEL` defaults,
   enters `hooks.agent_context`, and delegates to `_agent_loop`.
5. `_agent_loop` builds a bounded request copy when context management is
   enabled, then calls `config.client.messages.create`. A non-tool response
   triggers the `Stop` hooks and returns; a tool response is converted into
   tool-result messages in the original history and the model is called again.
6. For each tool block, `PreToolUse` runs before the handler and `PostToolUse`
   runs after it. A blocker becomes the tool-result content and the handler is
   skipped.
7. `main.py` prints text blocks from the last assistant message and atomically
   saves the bounded summary and file-operation metadata under the configured
   Sanchex runtime directory.

There is no async task, thread, queue, HTTP route, or database transaction in
this flow. Do not describe a new feature as asynchronous unless its task
explicitly changes that runtime contract.

## Shared Agent Loop

`agent.agent_loop(messages, *, tools, handlers, system=None, model=None,
max_tokens=8000, agent_name="main", max_iterations=20, audit_log=None,
context=None, deadline=None, run_state=None)` is the reusable boundary. Pass tool schemas and callables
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

`deadline` is an optional finite monotonic timestamp. When present, the loop
checks it before and after request-view construction, after each synchronous
model call, and around tool/hook execution. An already-running synchronous call
is not killed; when it returns late, `AgentRunState` records `timeout` and late
assistant text cannot become a successful leaf result. When a late response
contains real tool IDs, each ID still receives a timeout or `batch_aborted`
result before the terminal timeout event is appended.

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

The restricted adapter constructs aligned registries from an explicit
allowlist (the exact pattern is in `subagent.py`):

```python
schemas, handlers = build_subagent_registries(
    {"read_file", "glob", "load_skill"}
)
assert {tool["name"] for tool in schemas} == set(handlers)
```

`memory_propose` and `memory_search` are main-agent tools. The model never gets
`memory_approve`, `memory_reject`, or `memory_archive`; those mutations belong
to exact `/memory` CLI commands. Their handlers obtain the store and hashed
session provenance from a process-local `ContextVar`, not from model input.
Restricted subagents exclude both memory tools and enter an isolated memory
runtime scope. See [Structured Memory](./structured-memory.md) for the complete
event, review, and retrieval contract.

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

## Scenario: Bounded Subtask Orchestration

### 1. Scope / Trigger

Use this contract whenever code delegates `research`,
`implementation_analysis`, or `code_review` work through the `subagent` tool
or the programmatic API. The MVP is synchronous and process-local; `parallel`
means ordered fan-out/join, not simultaneous execution.

### 2. Signatures

```python
@dataclass(frozen=True)
class SubtaskSpec:
    task_id: str
    task: str
    kind: str

@dataclass(frozen=True)
class OrchestrationPolicy:
    allowed_tools: frozenset[str] = DEFAULT_ALLOWED_TOOLS
    max_depth: int = 1
    max_iterations: int = 20
    timeout_seconds: int = 120
    max_tasks: int = 6
    max_concurrency: int = 1
    max_task_chars: int = 12_000
    max_output_chars: int = 12_000

def orchestrate_subtasks(
    mode: str,
    tasks: list[SubtaskSpec],
    *,
    policy: OrchestrationPolicy | None = None,
    audit_log: list[dict[str, object]] | None = None,
) -> OrchestrationResult: ...

def execute_subagent_task(...) -> SubagentExecution: ...
def run_subagent_task(task: str, *, context=None) -> str: ...
```

### 3. Contracts

- Modes are `single`, `parallel`, and `chain`; kinds are `research`,
  `implementation_analysis`, and `code_review`.
- Default leaf tools are exactly `read_file`, `glob`, and `load_skill`.
  Trusted Python code may add `bash`; no policy may add `write_file`,
  `edit_file`, `todo_write`, or `subagent`.
- The model tool accepts legacy `task`, or `mode` plus `tasks[]` items with
  exactly `id`, `task`, and `kind`. It exposes no policy or budget fields.
- Every leaf receives a new in-memory `ConversationContext` unless the legacy
  Python wrapper is explicitly given one. Task-kind text extends only the leaf
  system string and never mutates `config.SYSTEM`.
- A `ContextVar` owns call depth. A call observed at depth 1 returns
  `recursion_limit` before a second leaf/model request and resets the token in
  `finally`.
- `parallel` executes every sibling in input order. `chain` passes only the
  previous bounded success text; after the first failure, later records are
  `blocked` with `code="chain_blocked"` and causal task metadata.
- Results and audit remain in memory. The orchestrator never calls
  `SessionStore` and never persists task text, messages, or outputs.

### 4. Validation & Error Matrix

| Condition | Status/code | Leaf/model call |
| --- | --- | --- |
| Invalid mode, shape, empty task, duplicate/empty ID | `policy_rejected` / `invalid_request` | none |
| More than policy task count (hard cap 6) | `policy_rejected` / `task_limit` | none |
| Task over policy input limit (hard cap 12,000) | `policy_rejected` / `task_input_limit` | none |
| Unsupported kind | `policy_rejected` / `invalid_task_kind` | none |
| Unknown, mutating, todo, or recursive tool | construction error / `invalid_tool_policy` | none |
| Numeric policy non-positive or over its hard cap | construction error | none |
| Nested orchestration | `policy_rejected` / `recursion_limit` | no second-level call |
| Leaf deadline reached | task `failure` / `timeout`, retryable | no later step |
| Loop budget reached | task `failure` / `loop_limit` | no later model call |
| Parallel mix of success/failure | aggregate `partial` / `partial_failure` | all siblings run |
| Chain first failure | aggregate `failure`; remaining `chain_blocked` | blocked tasks do not run |

### 5. Good / Base / Bad Cases

- Good: a three-task parallel request returns three ordered records even when
  the middle task fails, and the aggregate status is `partial`.
- Base: legacy `{"task":"inspect"}` becomes one `research` task in `single`
  mode and returns compact JSON.
- Bad: exposing `allowed_tools`, starting a nested model loop, sharing sibling
  contexts, treating `parallel` as concurrent, or returning late text after a
  timeout.

### 6. Tests Required

- `tests/test_orchestration.py`: frozen public records, every mode, stable
  ordering/status, hard caps, recursion with zero second-level calls, trusted
  bash opt-in, chain causes, audit bounds, and aggregate metadata retention.
- `tests/test_subagent_context.py`: aligned strict registries, isolated context,
  task-kind system text, direct input cap, invalid kinds, and timeout precedence.
- `tests/test_agent.py`: fake-clock checks before model/tool work, after context
  construction, after late responses, and one result per real tool ID.
- `tests/test_tools.py`: legacy and structured schema/handler compatibility and
  absence of model-visible policy escalation fields.

### 7. Wrong vs Correct

Wrong: invoke unrestricted handlers or recursively expose the tool.

```python
agent_loop(messages, tools=TOOLS, handlers=TOOL_HANDLERS)
```

Correct: validate policy first, then build aligned leaf registries and reuse the
shared loop with caller-owned terminal state.

```python
tools, handlers = build_subagent_registries(policy.allowed_tools)
state = AgentRunState()
agent_loop(
    messages,
    tools=tools,
    handlers=handlers,
    deadline=deadline,
    run_state=state,
)
```

## Global State And Concurrency

`config.SYSTEM`, `config.client`, `skills.SKILL_REGISTRY`, `hooks.HOOKS`,
`hooks._SETUP_COMPLETE`, and `state.CURRENT_TODOS` are module-level state. The
runtime is synchronous and does not provide per-agent todo namespaces or
concurrent setup isolation. New code must not imply that these values are
thread-safe or session-local without adding an explicit design and tests.
