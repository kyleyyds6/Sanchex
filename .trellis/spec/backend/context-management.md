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
    max_file_events=64,
    max_event_field_chars=256,
    max_summary_item_chars=320,
)

ConversationContext(
    *, budget=None, summary="", file_events=None, workdir=None
).build_request(system, messages) -> ContextView

agent_loop(..., audit_log=None, context: ConversationContext | None = None)

SessionStore(root).load(session_id) -> tuple[SessionData, str | None]
SessionStore(root).save(data) -> str | None

run_subagent_task(task, *, context: ConversationContext | None = None) -> str
```

`main._open_session()` stores runtime state under
`.trellis/.runtime/sessions/`. `SANCHEX_SESSION_ID` selects a recoverable
session; when it is absent, each CLI process receives a new one-shot ID.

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
- Successful `bash`, `read_file`, and `glob` output is bounded at the tool
  boundary. When a `ConversationContext` is supplied, other successful
  handlers are bounded before becoming model-visible and carry a source and
  omitted-character marker. Existing `Error:` strings and structured failure
  envelopes are not passed through the success truncator.
- Session JSON is versioned, written through a same-directory temporary file,
  flushed, and atomically replaced. Session paths remain inside the store root.
- Loaded event strings are redacted and loaded paths are normalized again;
  persisted data is not trusted merely because this process wrote it earlier.
- Subagents use no main-session context by default. Programmatic callers may
  pass a separate `ConversationContext`; the restricted tool set still excludes
  recursive `subagent` calls.

### 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| Any positive budget is zero, negative, boolean, or non-integer | Raise `ValueError`; only summary and event-count limits may be zero. |
| System plus mandatory messages exceeds `max_chars` | Keep the system and mandatory protocol messages; return `report.over_budget=True`. |
| Tool IDs are missing or mismatched | Do not classify adjacent messages as one atomic exchange. |
| Successful tool output exceeds its limit | Preserve head and tail, inject `[truncated source=... omitted=... chars]`, and remain within the limit. |
| Event path is absolute or escapes `workdir` | Store `<outside-workspace>` instead of the supplied path. |
| Summary or event contains an assignment-shaped secret, quoted secret, bearer token, or API token | Replace the credential value before injection or persistence. |
| Session file is missing or disappears during load | Return an empty `SessionData` with no diagnostic. |
| Session JSON is unreadable, oversized, invalid, wrong-version, or belongs to another key | Return empty state and a fixed bounded diagnostic; do not overwrite the archive during load. |
| Atomic session save fails | Remove the temporary file when possible and return `Session data could not be saved`. |

### 5. Good / Base / Bad Cases

- Good: a long history is summarized, a matching tool exchange and latest user
  prompt remain intact, and the caller's original list still contains every
  message.
- Base: a short history with no persisted state is passed as an equal deep copy
  with no injected marker and no dropped messages.
- Bad: deleting old messages in place, retaining a `tool_use` without its
  matching result, persisting file content, or trusting a path from session JSON.

### 6. Tests Required

- `tests/test_context.py`: equal-copy behavior, budget pressure, exact tool-ID
  pairing, deterministic/redacted summaries, marker retention, event metadata,
  and explicit over-budget reporting.
- `tests/test_session_store.py`: save/load, session isolation, bounds, secret
  redaction, path containment, corrupt/unknown archives, disappearing files,
  and absence of leftover `*.tmp` files.
- `tests/test_agent.py`: fake-client assertion that context is used for the
  request copy while original history and failure envelopes stay compatible.
- `tests/test_tools.py`: direct bash/read/glob output limits plus empty-result
  strings.
- `tests/test_main_session.py`: explicit restore, default ID isolation, corrupt
  fallback, and final save on EOF.
- `tests/test_subagent_context.py`: default isolation, explicit forwarding, and
  continued exclusion of recursive delegation.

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
