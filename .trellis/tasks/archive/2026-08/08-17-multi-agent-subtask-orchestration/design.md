# Technical design: bounded Multi-Agent subtask orchestration

## Architecture and ownership

Add a root-level `orchestration.py` module. It owns request normalization,
policy validation, mode scheduling, result aggregation, and model-facing JSON
serialization. This keeps orchestration out of the CLI, the generic ReAct loop,
and the tool registry.

Existing module responsibilities remain:

- `agent.py` owns the reusable synchronous model/tool loop. It receives one
  optional execution deadline extension but does not learn about orchestration
  modes.
- `subagent.py` owns one leaf-agent execution and restricted registry creation.
  It continues to reuse `agent_loop` and never owns a second model loop.
- `tools.py` owns the Anthropic schema and the delayed adapter that converts a
  model-selected `subagent` call into an orchestration request.
- `context.py` continues to own request and output character budgets.
- `session_store.py` is unchanged; orchestration has no durable state.

Import direction:

```text
main -> tools
tools -(lazy handler)-> orchestration -> subagent -> agent
orchestration -> context
subagent -> context
subagent -> tools  # completed schemas/handlers; existing edge
```

`orchestration.py` must not import `main.py`. `tools.py` retains a delayed
import so `subagent.py` can continue importing the completed registries from
`tools.py` without a module-load cycle. The graph includes the existing
`subagent -> tools` edge; `tools -> orchestration` is invoked only from the
handler after `tools.py` has finished module initialization.

## Public contracts

Use typed, immutable request/policy records and explicit result records. Exact
names may be adjusted during implementation, but the behavioral contract is:

```python
OrchestrationMode = Literal["single", "parallel", "chain"]
SubtaskKind = Literal["research", "implementation_analysis", "code_review"]

@dataclass(frozen=True)
class SubtaskSpec:
    task_id: str
    task: str
    kind: str

@dataclass(frozen=True)
class OrchestrationPolicy:
    allowed_tools: frozenset[str]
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
```

Policy construction validates positive integers before any model request. The
hard caps are `depth=1`, `iterations=20`, `timeout=120`, `tasks=6`,
`concurrency=1`, `task input=12_000`, and `output=12_000`. Programmatic callers
may lower numeric limits. Values above a hard cap are rejected rather than
silently clamped.

The default allowed set is `read_file`, `glob`, and `load_skill`. A trusted
programmatic caller may opt into `bash`; it still cannot add `write_file`,
`edit_file`, `todo_write`, or `subagent`. The model-facing adapter always uses
the default safe policy and exposes no permission or budget escalation fields.
Unknown tool names are rejected as `invalid_tool_policy` before any model
request. Leaf tools are invoked only by `agent_loop`, so bash opt-in still
passes through `PreToolUse`; the orchestrator never calls a handler directly.

An internal `ContextVar[int]` records orchestration call depth. The public API
reads and increments it around leaf execution and restores it in `finally`.
Any orchestration call observed at depth 1 is rejected with
`recursion_limit` before request normalization can start a model loop. Depth is
not accepted from tool/model input, so it cannot be lowered or forged by a
delegated agent.

## Tool compatibility

Keep the public tool name `subagent`. The existing input remains valid:

```json
{"task": "inspect the parser"}
```

It normalizes to one `research` task in `single` mode. Extend the schema with
optional `mode` and `tasks` fields for multi-task calls. Each item contains only
`id`, `task`, and `kind`; unknown fields remain invalid. Because the local
schema validator does not implement `oneOf`, cross-field rules are enforced by
the handler:

- `single` accepts exactly one normalized task;
- `parallel` and `chain` accept 1 to 6 tasks;
- `task` and `tasks` cannot describe conflicting inputs;
- task IDs are non-empty, unique, and at most 256 characters;
- task kind is one of the three supported enum values;
- task text is non-empty and at most 12,000 characters before execution.

The tool handler returns compact JSON. It catches request/policy validation
errors and returns a structured orchestration failure; it does not expose a
Python exception to the model.

## Leaf execution

Expand the subagent adapter with a structured leaf-execution function while
preserving `run_subagent_task(task, *, context=None) -> str` as a compatibility
wrapper. The wrapper keeps its signature and text return shape but uses the new
strict read-only single-task policy by default.

For each leaf:

1. Build aligned tool schemas and handlers from the policy allowlist.
2. Verify the set never contains write tools, todo mutation, or `subagent`.
3. Create an independent in-memory `ConversationContext` whose tool-output
   budget matches the task result limit.
4. Add the task-kind instruction to `SUBAGENT_SYSTEM` without modifying the
   process-wide `config.SYSTEM`.
5. Invoke the shared `agent_loop` with a distinct bounded agent name and the
   caller-owned audit sink.
6. Convert the terminal state and latest text into a typed leaf result.

Task-kind validation happens before registry construction. Invalid values use
`invalid_task_kind` and never call the leaf runner.

Siblings never share mutable message history or a `ConversationContext`.
`chain` passes only the previous task's bounded successful result into the next
task's user message. It does not pass raw messages, prompts, tool results, or
audit entries.

## Mode scheduling

All modes are synchronous in MVP:

- `single`: execute one leaf and return its result directly in the aggregate.
- `parallel`: iterate tasks in input order, execute every leaf independently,
  and join all results in input order. No cross-task fail-fast occurs.
- `chain`: execute in input order. On the first non-success result, stop. Emit a
  `blocked` result for every later task with `cause_task_id` and `cause_code`.

Aggregate status rules:

- `success`: every executed task succeeded;
- `partial`: a parallel request contains both success and non-success results;
- `failure`: no parallel task succeeded, or a single/chain task failed;
- `policy_rejected`: the request is rejected before leaf execution.

Task-level codes preserve underlying diagnoses such as `timeout`,
`tool_error`, `command_blocked`, `user_rejected`, and `loop_limit`. The
orchestration layer adds distinct codes such as `invalid_request`,
`task_limit`, `recursion_limit`, `output_limit`, and `chain_blocked`. It does
not use `batch_aborted`, which remains specific to one model tool batch.

## Timeout and cancellation

Use a monotonic deadline. Add an optional deadline to `agent_loop` so it can
stop before a new model request or tool handler starts. The default remains
`None`, preserving all current main-agent behavior.

Keep `agent_loop`'s list return type for compatibility. Add an optional
caller-owned `AgentRunState` containing only bounded terminal metadata such as
`terminal_code`, `iteration`, and `timed_out`. The loop sets this state after
every pre/post model and pre/post handler deadline check. Structured leaf
execution reads `AgentRunState` before inspecting assistant text; a timeout
therefore wins over any late response. The compatibility string adapter maps a
terminal timeout to a bounded timeout message rather than returning late text.

If a deadline expires after a model response contains real tool-use blocks,
the execution state emits a timeout result for the first unstarted/late block
and preserves one result per remaining ID using the existing tool-batch abort
contract. It appends those results before returning and does not make another
model request.

If the deadline expires while a synchronous model request or handler is
already in flight, MVP cannot preempt the Python call. When control returns,
the leaf is marked `timeout`, late text is not exposed as success, and no new
model/tool step starts. Hard process cancellation, async client migration, and
background workers are out of scope.

Tests use an injected or patched monotonic clock; they must not sleep for 120
seconds.

## Output, audit, and context boundaries

- Each leaf text result is bounded to 12,000 characters with a deterministic
  truncation marker.
- Programmatic results retain every task's status/code even when text is
  truncated.
- The model-facing aggregate JSON is also bounded to 12,000 characters. Reduce
  leaf text before dropping any task ID, status, code, cause, or retryability
  metadata.
- Error messages remain at most 1,000 characters. Audit string fields remain
  at most 256 characters.
- Audit is a caller-owned in-memory sink. Add bounded task ID, kind, and mode
  metadata without prompts, task text, tool arguments, exception bodies, or
  output text.
- No orchestration request, queue, model response, or task output is written to
  `SessionStore`. The main CLI may persist its existing summary and file-event
  metadata after receiving the bounded tool result.

## Compatibility and rollback

- Existing `{task: string}` subagent calls and the public string-returning
  `run_subagent_task` remain valid.
- Main-agent behavior is unchanged when no orchestration deadline/policy is
  supplied.
- Tool schema and handler registrations change together.
- The restricted leaf registry always excludes recursive delegation.
- No new dependency, CLI command, database, queue, thread, or async runtime is
  introduced.

Rollback is file-local: remove `orchestration.py`, restore the original
`subagent` schema/handler and adapter, and remove the optional deadline path.
No persisted data migration is required.

## Risks

- The model request/client call is synchronous, so the 120-second deadline is
  cooperative at runtime boundaries rather than a hard kill.
- Extending the existing tool schema must preserve the old single-task shape
  while rejecting ambiguous combinations deterministically.
- Global setup/hooks remain process-wide. Tests must restore all mutated
  globals and must not assert thread-safety.
- Model-visible aggregate truncation must never remove failure/cause metadata.
