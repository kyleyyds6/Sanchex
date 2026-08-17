# Runtime Architecture

## End-To-End Flow

The runtime is synchronous and uses a mutable message list as the conversation
context:

1. `sanchex.app` calls `trigger_hooks("Setup")`, loads optional MCP tools,
   synchronizes the generated memory Markdown, and opens a one-shot or
   explicitly named session.
2. An exact `/memory` command is executed directly by the CLI before hooks,
   model history, or either agent loop. For an ordinary query, the app calls
   `trigger_hooks("UserPromptSubmit", query)`, replaces the request-scoped
   relevant-memory block, and appends a user message.
3. The app constructs `MainAgent` with the merged runtime tools and handlers,
   including the two model-visible memory adapters, then calls
   `MainAgent.run(MainTurn(...))` with the session's `ConversationContext`.
4. The main loop selects `config.SYSTEM` and `config.MODEL` defaults, enters
   `hooks.agent_context`, and owns the complete main-agent lifecycle.
5. The loop builds a bounded request copy when context management is
   enabled, then calls `config.client.messages.create`. A non-tool response
   triggers the `Stop` hooks and returns; a tool response is converted into
   tool-result messages in the original history and the model is called again.
6. For each tool block, `PreToolUse` runs before the handler and `PostToolUse`
   runs after it. A blocker becomes the tool-result content and the handler is
   skipped.
7. The app prints text blocks from the last assistant message and atomically
   saves the bounded summary and file-operation metadata under the configured
   Sanchex runtime directory.

Both agent loops and every handler boundary remain synchronous. The only async
exception is private to `sanchex.mcp.runtime`: one daemon thread owns one
asyncio loop and all external MCP SDK contexts. No asyncio object escapes into
either loop, and the runtime still has no HTTP route, queue, or database
transaction.

## Independent Agent Loops

`MainAgent.run(MainTurn)` and `Subagent.run(SubagentTask)` are the application
boundaries. `sanchex.agents.main.loop` and
`sanchex.agents.subagent.loop` each own a complete model/tool state machine,
run state, deadline checks, and hook order. Neither loop imports or calls the
other, and neither uses a mode flag or shared base class. The legacy
`agent.agent_loop(...)` and `subagent.execute_subagent_task(...)` functions
remain compatibility adapters.

Both loops append assistant and tool-result messages to their supplied mutable
history; callers own that history and should not silently replace it. The
subagent normally creates a one-task history and isolated context internally,
while the main agent receives the CLI's caller-owned conversation history.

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

`deadline` is an optional finite monotonic timestamp. When present, each loop
checks it before and after request-view construction, after each synchronous
model call, and around tool/hook execution. An already-running synchronous call
is not killed; when it returns late, that loop's own run state records
`timeout`, and late assistant text cannot become a successful result. When a
late response contains real tool IDs, each ID still receives a timeout or
`batch_aborted` result before the terminal timeout event is appended.

When a final response is forced by a `Stop` hook, the hook's returned text is
appended as a user message and the loop continues. A new hook or handler must
preserve this message-shape behavior unless the task explicitly changes the
conversation protocol.

See [Context Management](./context-management.md) for request-copy ownership,
retention priority, tool-pair atomicity, summary injection, and session storage.

## Tool Extension Contract

Add a main tool as one `ToolDefinition` in
`sanchex.tools.main_registry`. A definition owns the exact public name,
Anthropic input schema, description, and handler. `build_main_registry`
produces aligned `TOOLS` and `TOOL_HANDLERS`; never maintain an unrelated schema
list and handler map by hand.

Dynamic MCP tools are the deliberate exception to editing those module-level
registries. `sanchex.app` passes built-ins into `MCPRuntime.load` and receives
deep-copied, aligned schemas/handlers for that main-agent run. Never mutate the
built-in registries or derive a restricted subagent registry from the merged
MCP snapshot.

The handler receives the schema's named fields as keyword arguments and returns
text consumed as `tool_result.content`. An unknown name produces a structured
`tool_result` with `code="unknown_tool"` and the stable message `Tool is not
registered`; do not rely on an exception for normal schema mistakes.

The restricted adapter constructs aligned registries from an explicit
catalog in `sanchex.tools.subagent_registry`; it does not import or filter the
main registry:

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

## Scenario: Canonical Package And Independent Agent Loops

### 1. Scope / Trigger

Use this contract when moving runtime code, changing repository-controlled
imports or invocation guidance, adding an agent capability, changing a tool
registry, or altering either model/tool loop. It prevents compatibility aliases,
agent lifecycle policy, and tool availability from becoming coupled again.

### 2. Signatures

```python
MainAgent(tools=schemas, handlers=handlers).run(MainTurn(messages=history))
Subagent().run(SubagentTask(task=task, kind=kind, allowed_tools=allowed))

build_main_registry(handlers, skill_list_max_limit=30) -> (schemas, handlers)
build_subagent_registries(allowed_tools) -> (schemas, handlers)
```

Legacy imports remain module-identity aliases, for example:

```python
import agent
import sanchex.agents.main.loop
assert agent is sanchex.agents.main.loop
```

### 3. Contracts

- Canonical implementation modules live under `sanchex/`. Root modules contain
  only script forwarding or `sys.modules` identity aliases; they never hold a
  second copy of mutable globals.
- Repository-controlled production modules, ordinary tests, and documentation
  examples import canonical `sanchex.*` names. Legacy root names appear only in
  forwarding shims and explicit compatibility assertions.
- Tests may consume stable public exports from a capability package, but mocks
  and monkeypatches target the concrete canonical owner where runtime code
  performs the lookup.
- `python main.py` and `python -m sanchex` call the same
  `sanchex.app.run_cli` composition root.
- Main and subagent loop modules each own their run state, execution state,
  deadline checks, hook order, and model/tool control flow. Neither imports,
  calls, subclasses, or aliases the other loop.
- Comparable tool-result JSON, retry, batch-abort, deadline, loop-limit, and
  Stop-hook message behavior is enforced by common contract tests, not shared
  lifecycle code.
- Each `ToolDefinition` pairs one schema with one callable. The main builder
  lists all built-ins; the subagent builder lists only its own explicit safe
  catalog and never imports or filters `main_registry`.
- Restricted subagents expose exactly `read_file`, `glob`, and `load_skill`.
  Trusted programmatic policy may add only `bash`; memory, MCP, mutation, todo,
  and recursive delegation remain unavailable.

### 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| Duplicate or empty `ToolDefinition.name` | `build_registry` raises `ValueError` before publication. |
| Main schema/handler mismatch | Main builder construction fails; never publish a partial registry. |
| String/non-collection subagent allowlist | Raise `ValueError`; build no leaf registry. |
| Unknown or forbidden subagent tool | Raise `ValueError` naming only bounded tool names; run no leaf model call. |
| Root and canonical module are different objects | Compatibility test fails; do not work around it with duplicated state synchronization. |
| A canonical source or ordinary test imports a legacy root name | The AST package-structure test reports the repository-relative path, line, and legacy root; migrate the consumer to the canonical owner. |
| Either loop imports the other owner | Static architecture test fails. |
| Same contract input yields different wire result | Contract test fails; decide explicitly whether behavior should migrate before changing either side. |

### 5. Good / Base / Bad Cases

- Good: a new main-only tool is added as one definition, appears in aligned
  main snapshots, and remains absent from both leaf registries.
- Base: the dedicated compatibility test proves old `import tools` and new
  `import sanchex.tools.registry` return the same module object and observe the
  same patched `WORKDIR` and registries.
- Bad: a generic loop with `is_subagent` branches, a shared loop base class with
  lifecycle overrides, filtering MCP-merged main tools for leaves, or a root
  compatibility file that uses `from ... import *` and duplicates globals.
- Bad: an ordinary test uses `import tools`, or patches a package re-export
  instead of the canonical module that owns the runtime lookup.

### 6. Tests Required

- `tests/test_package_structure.py`: assert the exact 13-name legacy alias set,
  every legacy/canonical pair's object identity, both entry points, public type
  ownership, and leaf-registry independence. Its AST guard scans
  `sanchex/**/*.py` and ordinary `tests/test*.py`, excluding only this dedicated
  compatibility test, and rejects absolute `import`/`from` statements plus
  literal positional `importlib.import_module(...)` and `__import__(...)`
  calls that name a legacy root.
- `tests/test_agent_interfaces.py`: one-turn/one-task facades and static loop
  import independence.
- `tests/test_agent_contracts.py`: run the same failed batch, deadline,
  iteration-limit, and Stop-hook cases through both loops and assert codes,
  causal IDs, model-call counts, run state, and message shape.
- `tests/test_tools.py` and `tests/test_subagent_context.py`: schema/handler
  identity, explicit allowlists, memory isolation, and no recursive delegation.

### 7. Wrong vs Correct

Wrong: reuse one control flow and derive leaf availability from the main set.

```python
agent_loop(messages, is_subagent=True)
leaf_tools = [tool for tool in main_tools if tool["name"] in allowed]
```

Correct: use independent entry points and independently declared registries.

```python
main = MainAgent(tools=main_tools, handlers=main_handlers)
leaf = Subagent()
result = leaf.run(SubagentTask(task=task, allowed_tools=allowed))
```

Wrong: make a business test depend on compatibility imports or patch a facade
that does not own the runtime lookup.

```python
import tools
from context import ConversationContext
```

Correct: import the public value canonically and patch the concrete owner.

```python
from sanchex.context import ConversationContext
from sanchex.tools import registry as tools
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

`skills._scan_skills` clears `SKILL_REGISTRY`, scans the ordered roots from
`config.skill_roots()`, and considers sorted immediate child directories only.
It parses deliberately flat frontmatter, isolates invalid/unreadable entries,
keeps the first exact duplicate name, and stores raw manifest text. Setup puts
only a bounded metadata preview into `config.SYSTEM`; `list_skills` searches and
pages the full metadata index, while `load_skill(name, offset=0)` loads one
bounded body chunk on demand. Unknown names return bounded actionable
`Error: ...` text rather than raising or injecting the full catalog.

`sanchex.config` loads `.env` at import time, sets `WORKDIR` to `Path.cwd()`, resolves
`SANCHEX_HOME` on demand, creates the Anthropic client, and requires `MODEL_ID`.
An empty `SANCHEX_HOME` means `<WORKDIR>/.sanchex`; a relative value is anchored
to `WORKDIR`. These import-time side effects are current behavior: tests and
tools that import runtime modules must provide a valid environment and must
restore any global prompt or registry they change.

## Scenario: MCP And On-Demand Skill Loading

### 1. Scope / Trigger

Use this contract whenever code changes external MCP configuration, SDK
transport/session lifecycle, dynamic main-agent tools, skill discovery roots,
or model-visible skill catalogs/bodies. These boundaries accept local and
external data, so validation, size bounds, redaction, and cleanup are part of
the feature rather than optional hardening.

### 2. Signatures

```python
def skill_roots() -> tuple[Path, ...]: ...
def mcp_config_path() -> Path: ...

class MCPRuntime:
    @classmethod
    def load(
        cls,
        *,
        base_tools: list[dict],
        base_handlers: Mapping[str, Callable[..., str]],
        config_path: Path,
        workdir: Path,
        connection_factory: ConnectionFactory | None = None,
    ) -> "MCPRuntime": ...

    @property
    def tools(self) -> list[dict]: ...
    @property
    def handlers(self) -> dict[str, Callable[..., str]]: ...
    @property
    def diagnostics(self) -> tuple[str, ...]: ...
    def close(self) -> None: ...

def setup_skills() -> tuple[str, ...]: ...
def list_skills(query: str = "", offset: int = 0, limit: int = 20) -> str: ...
def load_skill(name: str, offset: int = 0) -> str: ...
```

### 3. Contracts

- `<SANCHEX_HOME>/mcp.json` is optional. Its exact top-level shape is
  `{"mcpServers": {<server-id>: <server-config>}}`, and declaration order is
  significant. Server IDs match `[A-Za-z0-9_-]{1,64}`.
- Runtime dependencies are declared directly as `mcp>=2,<3` and
  `httpx2>=2.5,<3`; the latter supplies the public timeout object passed to the
  SDK's Streamable HTTP client factory.
- `stdio` accepts `command`, optional string `args[]`, string-map `env`, `cwd`,
  and timeouts. `streamable-http` accepts an `http`/`https` `url`, string-map
  `headers`, and timeouts. `transport` may be inferred only when exactly one of
  `command` or `url` is present. Unknown/mixed fields invalidate that entry.
- `${NAME}` expands in string configuration fields. A missing variable
  invalidates only that server; expanded values, raw exceptions, headers,
  arguments, and result bodies never appear in diagnostics.
- Connect/discovery defaults to 10 seconds and calls default to 60 seconds;
  configured values must be positive finite numbers at most 300. At most 16
  servers and 128 discovered tools are accepted, with bounded diagnostics.
- Public names are stable `mcp__<server>__<tool>` identifiers. Invalid schemas
  and any normalized collision are skipped before publication. `tools` and
  `handlers` are deep-copied aligned snapshots and built-in registries remain
  unchanged.
- One daemon asyncio loop serves all MCP servers. Each `_SDKConnection` creates
  one long-lived owner task; that same task must enter and exit its SDK `Client`
  and transport contexts. Calls use the same loop plus a per-server lock, while
  the public handler waits synchronously with a bounded bridge timeout.
- stdio uses `StdioServerParameters` and `stdio_client`. Streamable HTTP enters
  the object from `create_mcp_http_client` before passing that client into
  `streamable_http_client`; never pass the context-manager wrapper itself.
- Tool text/structured results are bounded during traversal/serialization,
  before concatenation. Image/audio bodies are omitted and represented only by
  bounded metadata. `is_error=True` and transport failures become redacted
  `Error: MCP ...` strings.
- `close()` is idempotent: reject new calls, cancel pending bridge futures,
  request bounded connection cleanup on the owner loop, then stop/join the
  daemon thread. `sanchex.app` protects it with `finally`, including when memory or
  session persistence raises.
- Skill roots are `<WORKDIR>/skills`, `<WORKDIR>/.agents/skills`, then
  `SANCHEX_SKILL_DIRS` split by `os.pathsep`, resolved and de-duplicated in that
  order. First exact skill name wins; every bad entry is isolated.
- The prompt preview is bounded by entries and characters. `list_skills` returns
  metadata only with `limit` 1..30. A small manifest is returned unchanged;
  a large manifest is retrieved through explicit `next_offset` chunks, each at
  most 11,000 characters.
- MCP and `list_skills` are main-agent capabilities. Restricted subagents keep
  their explicit built-in allowlists and may use only the existing
  `load_skill(name, offset=0)` adapter.

### 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| MCP file missing | Built-ins only, no diagnostic, no loop thread |
| Invalid JSON/top-level shape | MCP disabled with one bounded fixed diagnostic |
| Invalid/unreachable/discovery-timeout server | Close/skip only that server and continue later entries |
| Invalid/colliding/over-cap tool | Skip it; retain healthy tools and aligned registries |
| Call exceeds configured timeout | Return `Error: Timeout (<seconds>s)`; ReAct maps it to retryable `timeout` |
| SDK `is_error`, disconnect, or exception | Return redacted `Error: MCP ...`; ReAct maps it to `tool_error` |
| Runtime closes during/later than a call | Cancel/reject safely; repeated `close()` is a no-op |
| Skill root absent | Ignore it without diagnostic |
| Skill unreadable, invalid UTF-8/frontmatter/name | Skip entry and continue with a bounded diagnostic |
| Duplicate skill name | Keep the first entry and diagnose the later duplicate |
| Invalid list/load paging values | Return bounded `Error: ...`; never raise into the agent loop |
| Catalog/body exceeds prompt/result bound | Preview/paginate/chunk with an explicit continuation marker |

### 5. Good / Base / Bad Cases

- Good: one server times out during discovery, its connection closes, and a
  later healthy server still publishes a callable namespaced tool.
- Base: no `mcp.json` and no skill directories leave built-ins intact, inject a
  small empty catalog, and start no background thread.
- Bad: mutating global built-in registries, exposing MCP tools to subagents,
  entering and exiting an AnyIO/SDK context from different asyncio tasks,
  logging secret values, or building an unbounded result before truncation.

### 6. Tests Required

- `tests/test_mcp_runtime.py`: both transport configurations and SDK-shaped
  context lifecycle, owner-task identity, entered HTTP client use, strict
  validation/redaction, pagination/collisions, server/tool/diagnostic caps,
  discovery and call timeout isolation, bounded result normalization, copied
  registry snapshots, stopped-loop submission, cleanup, and idempotent close.
- `tests/test_config.py`, `tests/test_skills.py`, and `tests/test_tools.py`:
  ordered/de-duplicated roots, malformed entries, first-wins duplicates,
  bounded catalog/search/pages/chunks, and schema-handler alignment.
- `tests/test_main_session.py` and `tests/test_subagent_context.py`: merged tools
  only reach the main loop; every normal/error/interrupt/session-save path closes
  MCP; restricted registries never gain MCP or `list_skills`.
- `tests/test_agent.py` and `tests/test_hooks.py`: positive finite timeout text
  maps to one retryable timeout, while MCP logs expose argument keys but never
  values. Use fakes and immediate exceptions, never live servers or real waits.

### 7. Wrong vs Correct

Wrong: construct SDK contexts per call or publish into global registries.

```python
TOOLS.extend(discovered_tools)
return asyncio.run(client.call_tool(name, arguments))
```

Correct: keep SDK ownership behind one runtime and inject copied main-agent
snapshots into the existing synchronous loop.

```python
runtime = MCPRuntime.load(
    base_tools=TOOLS,
    base_handlers=TOOL_HANDLERS,
    config_path=config.mcp_config_path(),
)
try:
    agent = MainAgent(tools=runtime.tools, handlers=runtime.handlers)
    agent.run(MainTurn(messages=history))
finally:
    runtime.close()
```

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

Wrong: invoke the main loop with unrestricted handlers or recursively expose
the delegation tool.

```python
main_agent.run(MainTurn(messages=messages))
```

Correct: validate policy, build the explicit leaf registry, then call the
independent subagent interface and its own terminal state.

```python
tools, handlers = build_subagent_registries(policy.allowed_tools)
assert {tool["name"] for tool in tools} == set(handlers)
leaf = Subagent()
result = leaf.run(SubagentTask(
    task=task,
    kind=kind,
    allowed_tools=policy.allowed_tools,
    deadline=deadline,
))
```

## Global State And Concurrency

`config.SYSTEM`, `config.client`, `skills.SKILL_REGISTRY`, `hooks.HOOKS`,
`hooks._SETUP_COMPLETE`, and `state.CURRENT_TODOS` are module-level state. The
agent boundary is synchronous and does not provide per-agent todo namespaces or
concurrent setup isolation. The private MCP loop may touch only its runtime's
connection/lock/future state; it must not mutate these shared registries or
prompt globals. New code must not imply that module globals are thread-safe or
session-local without adding an explicit design and tests.
