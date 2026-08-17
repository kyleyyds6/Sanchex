# Repository Evidence: Structured Cross-Session Memory

## Current Runtime Flow

- `main.py:31-39` derives a CLI session ID and stores session archives under
  `config.sanchex_home() / "runtime" / "sessions"`.
- `main.py:65-94` maps `SessionData` into `ConversationContext` and saves the
  exported summary/file events after each turn and on exit.
- `main.py:97-129` owns the synchronous CLI lifecycle.
- `agent.py:748-925` owns the reusable synchronous model/tool loop. At
  `agent.py:861-880`, it asks `ConversationContext` for a request view and sends
  that view to the Anthropic client.

## Existing Persistence And Context Contracts

- `session_store.py:19-31` defines session schema version 1 with only
  `session_id`, `summary`, and `file_events`.
- `session_store.py:88-102` confines derived archive paths to the store root.
- `session_store.py:148-215` validates bounded JSON on load and uses a
  same-directory temporary file plus `os.replace` on save.
- `context.py:427-557` owns bounded summary/file-event state and exports only
  those values.
- `context.py:582-744` renders `[session-context]`, injects it into a deep
  request copy, and preserves mandatory protocol groups under budget pressure.
- `context.py:117-145` provides the existing credential redaction helper.
- `.trellis/spec/backend/context-management.md:64-96` forbids persisted raw
  history, prompts, file bodies, edit text, and shell output; loaded local state
  must be normalized and redacted again.
- `.trellis/spec/backend/context-management.md:39-60` reserves `.trellis` for
  Trellis and places new Sanchex writes under `SANCHEX_HOME`.

## Ownership Boundaries

- `.trellis/spec/backend/directory-structure.md:40-74` assigns CLI assembly to
  `main.py`, request budgeting to `context.py`, persistence to
  `session_store.py`, and recommends a new root module for an independent
  concern.
- `.trellis/spec/backend/runtime-architecture.md:3-28` defines a synchronous,
  caller-owned mutable message flow with no async queue or database.
- `.trellis/spec/backend/runtime-architecture.md:170-187` keeps subagent task
  text, messages, results, and audit bodies process-local and out of session
  persistence.
- `.trellis/spec/backend/logging-guidelines.md:24-53` permits bounded
  operational metadata but forbids full prompts, responses, bodies, output, and
  credentials.

## Existing Search And Tool Surface

- `tools.py:128-208` is the paired Anthropic schema/handler registry.
- `skills.py:97-112` rebuilds the global system prompt only for the skill
  catalog; it is not a per-request retrieval boundary.
- `hooks.py:39-67` exposes lifecycle callbacks, but existing hooks do not own
  durable state.
- Repository search found no runtime JSONL store, structured memory schema,
  generic tag index, candidate review workflow, or archival reducer.
- `.trellis/scripts/common/task_context.py:59-114,226-304` handles Trellis
  JSONL context manifests, but those records only point agents at spec/research
  files and are not a reusable runtime memory store.

## Test Surface

- `tests/test_session_store.py:11-135` covers bounded normalization, corrupt
  archives, path containment, redaction, and atomic persistence behavior.
- `tests/test_context.py:207-294` covers metadata-only events, path rejection,
  and bounded marker injection.
- `tests/test_main_session.py:15-157` covers explicit session restore, legacy
  migration, and corrupt-new-store precedence.
- `.trellis/spec/backend/quality-guidelines.md:3-18` defines Python 3.10+ and
  stdlib `unittest`; the authoritative check is
  `python -m unittest discover -s tests -p "test*.py" -v`.

## Planning Implications

- Use a dedicated root memory module as the single decoder, event taxonomy,
  reducer, query engine, and JSONL/Markdown persistence owner.
- Keep `ConversationContext` as a request-view adapter; it should receive an
  already-selected bounded memory view rather than parse storage records.
- Keep memory workspace-scoped under `SANCHEX_HOME`, separate from both
  per-session JSON and `.trellis` workflow state.
- Reuse the existing redaction semantics, validation style, containment checks,
  bounded diagnostics, and atomic replacement pattern without coupling the
  new memory event schema to `SessionData` version 1.
- Treat candidate capture policy as a product decision. The repository can
  establish integration points but cannot decide whether normal conversations
  should create pending memory automatically.
