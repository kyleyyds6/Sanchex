# Long-Session Context Management

## Scenario: Budgeted Requests And Recoverable Session Context

### 1. Scope / Trigger

Use this contract whenever code changes model request assembly, successful tool
output, conversation summaries, file-operation records, or CLI session recovery.
The goal is to bound model-visible context without replacing the caller-owned
message history or changing the ReAct tool-result protocol.

### 2. Signatures

```python
ContextBudget(
    max_chars=32_000,
    max_tool_output_chars=12_000,
    max_summary_chars=4_000,
    max_memory_chars=3_000,
    max_file_events=64,
    max_event_field_chars=256,
    max_summary_item_chars=320,
)

ConversationContext(
    *, budget=None, summary="", file_events=None, workdir=None
).build_request(system, messages) -> ContextView

ConversationContext.set_memory_context(text) -> None
ConversationContext.isolated_memory_context() -> context manager

MainAgent.run(MainTurn(..., context: ConversationContext | None = None))

SessionStore(root).load(session_id) -> tuple[SessionData, str | None]
SessionStore(root).save(data) -> str | None

Subagent.run(SubagentTask(..., context: ConversationContext | None = None))

config.resolve_sanchex_home(value, workdir) -> Path
config.sanchex_home() -> Path
```

### Design Decision: Keep Sanchex Runtime State Outside `.trellis`

`.trellis/` is owned by Trellis and contains workflow/task state. Sanchex uses
the project-local `.sanchex` directory by default so its summaries and file
metadata cannot be mistaken for Trellis active-task JSON. `SANCHEX_HOME` is the
explicit escape hatch for users who need the runtime state elsewhere.

```text
SANCHEX_HOME unset  -> <cwd>/.sanchex/runtime/sessions
SANCHEX_HOME=custom -> <cwd>/<custom>/runtime/sessions   # relative value
```

The CLI keeps a read-only compatibility path for old archives, but never writes
new Sanchex state back into `.trellis`.

`sanchex.cli.sessions.open_session()` stores runtime state under
`<SANCHEX_HOME>/runtime/sessions/`. When `SANCHEX_HOME` is unset or empty, its
default is `<cwd>/.sanchex`; relative values are resolved from `config.WORKDIR`
and absolute values are used directly. `SANCHEX_SESSION_ID` selects a
recoverable session; when it is absent, each CLI process receives a new
one-shot ID. A `.env` entry uses the root-directory form
`SANCHEX_HOME=.sanchex`; callers must not append `runtime/sessions` themselves.

### 3. Contracts

- `build_request` always returns a deep request copy and never removes or
  rewrites entries in the supplied `messages` list.
- The system prompt is never cropped. Character counts are the local budget
  approximation; there is no tokenizer dependency.
- Assistant `tool_use` blocks and the immediately following user
  `tool_result` blocks are atomic only when their complete ID sets match.
- The latest user prompt and latest complete tool exchange are mandatory.
  Failed, write, and edit exchanges have higher retention priority than old
  ordinary text.
- Dropped messages produce a deterministic, bounded local summary. No model
  request is used for summarization.
- Persisted context contains only the bounded summary and metadata-only file
  events (`seq`, `op`, relative `path`, `detail`, `status`, `output_size`). It
  never contains full history, prompts, file bodies, edit text, or shell output.
- Injected state is ordinary user text prefixed by `[session-context]`; it does
  not fabricate assistant messages or tool results.
- Approved cross-session memory is a separate ordinary user-text block prefixed
  by `[memory-context]`. `set_memory_context` replaces it for every outer turn,
  including with an empty value after a zero-match query. It is bounded by
  `max_memory_chars`, is never summarized, and is never returned by
  `export_state()` or written to `SessionStore`.
- Successful `bash`, `read_file`, and `glob` output is bounded at the tool
  boundary. When a `ConversationContext` is supplied, other successful
  handlers are bounded before becoming model-visible and carry a source and
  omitted-character marker. Existing `Error:` strings and structured failure
  envelopes are not passed through the success truncator.
- MCP text/structured/multimodal results are already normalized and bounded
  inside `sanchex.mcp.result` before its synchronous handler returns. Never collect
  an unbounded external result and rely only on the later context truncator.
- Session JSON is versioned, written through a same-directory temporary file,
  flushed, and atomically replaced. Session paths remain inside the store root.
- If the new session file is absent, the CLI may read the matching legacy file
  from `<cwd>/.trellis/.runtime/sessions/`; every save still targets the
  configured Sanchex directory and never deletes the legacy file. A corrupt or
  unsupported file already present in the new directory is authoritative and
  must not fall back to stale legacy state.
- Loaded event strings are redacted and loaded paths are normalized again;
  persisted data is not trusted merely because this process wrote it earlier.
- Subagents use no main-session context by default. Programmatic callers may
  pass a separate `ConversationContext`; the restricted tool set still excludes
  recursive `subagent` calls. Nested leaf execution temporarily hides and then
  restores any memory block on an explicitly supplied context.

### 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| Any positive budget is zero, negative, boolean, or non-integer | Raise `ValueError`; summary, memory, and event-count limits may be zero. |
| System plus mandatory messages exceeds `max_chars` | Keep the system and mandatory protocol messages; return `report.over_budget=True`. |
| Tool IDs are missing or mismatched | Do not classify adjacent messages as one atomic exchange. |
| Successful tool output exceeds its limit | Preserve head and tail, inject `[truncated source=... omitted=... chars]`, and remain within the limit. |
| Event path is absolute or escapes `workdir` | Store `<outside-workspace>` instead of the supplied path. |
| Summary or event contains an assignment-shaped secret, quoted secret, bearer token, or API token | Replace the credential value before injection or persistence. |
| Session file is missing or disappears during load | Return an empty `SessionData` with no diagnostic. |
| Session JSON is unreadable, oversized, invalid, wrong-version, or belongs to another key | Return empty state and a fixed bounded diagnostic; do not overwrite the archive during load. |
| `SANCHEX_HOME` is empty | Use `<cwd>/.sanchex`. |
| `SANCHEX_HOME` is relative | Resolve it against `config.WORKDIR`, not the process's later `cwd`. |
| New session file is absent and a legacy file exists | Load the legacy state, then write the next save to the new directory without deleting the old file. |
| New session file is present but invalid | Return its diagnostic and empty state; do not fall back to the legacy file. |
| Atomic session save fails | Remove the temporary file when possible and return `Session data could not be saved`. |
| Relevant memory changes from one user turn to the next | Replace the complete memory block; an empty result must clear the prior block. |
| Nested subagent receives a context with memory | Hide the block and memory runtime during the leaf call, then restore the caller's block. |

### 5. Good / Base / Bad Cases

- Good: a long history is summarized, a matching tool exchange and latest user
  prompt remain intact, and the caller's original list still contains every
  message.
- Base: a short history with no persisted state is passed as an equal deep copy
  with no injected marker and no dropped messages.
- Bad: deleting old messages in place, retaining a `tool_use` without its
  matching result, persisting file content or memory prompt text, reusing a
  prior turn's memory block, or trusting a path from session JSON.
- Good directory case: a valid legacy archive is read only when the configured
  archive is absent; the next save creates the configured archive and leaves
  the legacy file untouched.
- Base directory case: an empty `SANCHEX_HOME` and no archives produce an empty
  context whose future saves target `<cwd>/.sanchex/runtime/sessions/`.
- Bad directory case: hard-coding new state under `.trellis`, appending
  `runtime/sessions` inside `SANCHEX_HOME`, or replacing an invalid configured
  archive with stale legacy state.

### 6. Tests Required

- `tests/test_context.py`: equal-copy behavior, budget pressure, exact tool-ID
  pairing, deterministic/redacted summaries, both marker budgets, memory
  replacement/clearing, non-persistence, event metadata, and explicit
  over-budget reporting.
- `tests/test_session_store.py`: save/load, session isolation, bounds, secret
  redaction, path containment, corrupt/unknown archives, disappearing files,
  and absence of leftover `*.tmp` files.
- `tests/test_agent.py`: fake-client assertion that context is used for the
  request copy while original history and failure envelopes stay compatible.
- `tests/test_tools.py`: direct bash/read/glob output limits plus empty-result
  strings.
- `tests/test_config.py`: assert that empty/default input resolves to
  `<workdir>/.sanchex`, relative input remains under `workdir`, absolute input
  remains absolute, and `sanchex_home()` reads the process environment.
- `tests/test_main_session.py`: explicit restore, default ID isolation,
  configured directories, legacy migration, corrupt-new precedence, and final
  save on EOF. Assert the exact `store.root`, existence of the new archive,
  survival of the legacy archive, and the unreadable-new diagnostic.
- `tests/test_subagent_context.py`: default isolation, explicit forwarding, and
  continued exclusion of recursive delegation plus temporary memory-context
  and memory-runtime isolation/restoration.

Run `python -m unittest discover -s tests -p "test*.py" -v` from the root.

### 7. Wrong vs Correct

Wrong: mutate the history before a model request.

```python
messages[:] = messages[-10:]
client.messages.create(system=system, messages=messages)
```

Correct: construct a bounded request-only view and continue appending protocol
messages to the original caller-owned list.

```python
request = context.build_request(system, messages)
response = client.messages.create(
    system=request.system,
    messages=request.messages,
)
messages.append({"role": "assistant", "content": response.content})
```

Wrong: make Sanchex a second writer in Trellis's runtime directory.

```python
store = SessionStore(config.WORKDIR / ".trellis" / ".runtime" / "sessions")
data, diagnostic = store.load(session_id)
```

Correct: derive the write store from `SANCHEX_HOME` and keep legacy selection
inside the CLI migration boundary.

```python
store = SessionStore(config.sanchex_home() / "runtime" / "sessions")
data, diagnostic = load_session(store, session_id)
# save_session(store, ...) always writes the configured store.
```

## Subtask Context And Output Boundaries

- `orchestrate_subtasks` validates each user task at or below 12,000 characters
  before leaf execution. A lowered `max_task_chars` policy is enforced both by
  the orchestrator and the direct leaf adapter.
- Each orchestrated leaf creates a distinct `ConversationContext` with
  `ContextBudget.max_tool_output_chars == policy.max_output_chars`. It never
  inherits the main CLI or a sibling's summary, events, or message list.
- Chain input contains the current task plus only the prior bounded successful
  text. Fit prior text into the current task-input budget; never pass raw model
  messages, audit entries, or tool bodies.
- Bound every programmatic leaf output first. For model-facing aggregate JSON,
  reduce output text again until the total is at most 12,000 characters while
  retaining every task's ID, kind, status, code, retryability, and cause fields.
- Subtask messages and results are process-local. Do not add them to
  `ConversationContext.export_state`, file events, or `SessionStore`.

```python
leaf_context = ConversationContext(
    budget=ContextBudget(max_tool_output_chars=policy.max_output_chars)
)
```
