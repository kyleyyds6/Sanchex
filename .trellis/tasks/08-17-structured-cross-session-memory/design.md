# Structured Cross-Session Memory Design

## 1. Design Goals

The system must make durable knowledge available across main CLI sessions
without treating the conversation transcript as a database. It must keep review
authority with the user, preserve provenance and lifecycle history, and fit the
existing synchronous, bounded request architecture.

The minimum mechanism is an append-only logical event log plus a replayed
projection. This directly supports candidates, review, supersession, expiry,
and auditability. A database, embedding service, background worker, or model
extraction pass is not required for the MVP.

## 2. Invariants

1. JSONL is the machine-readable source of truth. Markdown is a generated,
   human-readable projection and is always rebuildable from JSONL.
2. Only approved, active, non-expired memories may enter request context.
3. A proposal never approves itself. Approval, rejection, and manual archival
   are direct main-CLI commands and are not exposed as model-callable tools.
4. Raw prompts, responses, file bodies, edit text, shell/tool output, subagent
   bodies, environment values, and credentials are never memory payloads.
5. All loaded data is untrusted and is validated, bounded, normalized, and
   redacted before replay or rendering.
6. Session summaries and structured memory remain separate stores. No session
   schema migration is needed.
7. Restricted subagents retain their current allowlist and receive neither
   memory tools nor automatic memory context.

## 3. Domain Model

### Memory types

- `user_preference`
- `project_fact`
- `technical_decision`
- `workflow_rule`

### Lifecycle states

- `pending`: proposed but not trusted or injectable.
- `active`: approved and eligible for retrieval.
- `rejected`: reviewed and declined; retained for audit.
- `archived`: formerly useful or no longer applicable; retained for audit.

Content is immutable after proposal. A correction is a new candidate that may
supersede an older memory. This avoids in-place edits that erase provenance.

### Event taxonomy

The central reducer recognizes exactly four actions:

- `proposed`: creates a pending memory and its immutable content/provenance.
- `approved`: moves a pending memory to active.
- `rejected`: moves a pending memory to rejected with a bounded reason.
- `archived`: moves a pending or active memory to archived with reason
  `manual`, `expired`, `conflict`, or `superseded` and an optional replacement
  memory ID.

Approving a candidate with `supersedes` IDs writes one `archived` event per
replaced memory and then the candidate's `approved` event in a single atomic
event-file replacement. A target declared in the candidate's `conflicts_with`
list is archived with reason `conflict`; any additional explicitly superseded
target uses reason `superseded`. Approval fails before writing when a declared
conflict is still active but absent from the command's `supersedes` set. Replay
itself has no hidden multi-record side effects.

### Replay validity

Events are consumed in physical line order. The decoder applies these rules:

- `version`, IDs, positive integer `seq`, action, timestamp, actor, and payload
  shape must validate before an event enters replay.
- Sequence gaps are valid, but an accepted `seq` must be greater than the last
  accepted sequence. Duplicate/out-of-order sequences are skipped.
- Duplicate accepted `event_id` values are skipped after the first.
- A second `proposed` event for an existing memory ID is skipped.
- Transition events for a missing memory, or transitions invalid for the
  current status, are skipped. Repeated terminal events are diagnostics and do
  not change the projection.
- Unknown versions/actions and malformed fields are skipped.

Every skipped line produces only a bounded diagnostic containing its physical
line number and stable reason code. Gaps and skipped lines do not prevent later
valid events from replaying.

## 4. Module Boundaries

### `memory_store.py` (new)

Owns the entire structured-memory contract behind a `MemoryStore` interface:

- frozen public records for events, projected memories, query results, and
  diagnostics;
- constants and validation for types, actions, statuses, tags, timestamps, and
  field/file limits;
- JSONL decode/normalize, event sequencing, event replay, and transition
  validation;
- proposal, review, due-expiry, query, relevance scoring, prompt rendering, and
  Markdown rendering;
- atomic JSONL replacement and atomic Markdown projection replacement;
- a small `ContextVar`-based runtime scope that gives memory tool handlers the
  current store and a hashed session source reference.

The module may reuse `context.redact_sensitive_text`, following the existing
`session_store.py` dependency direction. It imports neither `main.py`,
`agent.py`, nor `tools.py`.

### `context.py`

Remains the request-view owner. It gains:

- `ContextBudget.max_memory_chars`;
- an ephemeral `set_memory_context(text)` method;
- a `[memory-context]` block rendered alongside `[session-context]`;
- budget accounting that reserves only the bounded memory block and continues
  to preserve the system prompt, latest user prompt, and complete tool pairs.

The memory text is not returned by `export_state()` and therefore cannot leak
into per-session JSON. `context.py` does not parse memory events or import the
memory store.

### `main.py`

Owns lifecycle assembly:

1. Construct `MemoryStore(config.sanchex_home() / "runtime" / "memory")`.
2. Synchronize the Markdown projection and print only bounded diagnostics.
3. Enter the memory runtime scope using a one-way hash of the current session
   ID as provenance.
4. Before each outer CLI agent turn, expire due records, retrieve relevant
   active memories for the submitted query, render a bounded prompt view, and
   call `session_context.set_memory_context(...)` even when the rendered value
   is empty, so memory selected for a prior turn cannot leak into a later one.
5. Intercept exact `/memory` commands before appending to model history. The CLI
   directly performs list/search/approve/reject/archive actions and prints a
   bounded result; review authority never passes through the model loop.
6. Run the existing `agent_loop` unchanged for ordinary input.

A proposal performed during a tool loop affects the following user turn's
injected view. A direct review command runs between model turns and therefore
affects the next ordinary request immediately. The model can query a newly
proposed candidate within the same turn with the memory-search tool.

### `tools.py`

Adds two matched schemas and handlers:

- `memory_propose(memory_type, content, tags, expires_at?, conflicts_with?)`
- `memory_search(query?, tags?, status?, limit?)`

The handler, not the model, stamps `source.kind="model_proposal"`, the current
session hash, and current agent name. The model cannot label an inference as a
user-authored source and has no review mutation handler.

The main CLI recognizes these exact command families with `shlex`-style
argument parsing:

- `/memory pending [--tag TAG ...]`
- `/memory search QUERY [--tag TAG ...] [--status STATUS]`
- `/memory approve MEMORY_ID [--supersede MEMORY_ID ...]`
- `/memory reject MEMORY_ID [--reason TEXT]`
- `/memory archive MEMORY_ID [--reason TEXT]`

Unknown/malformed commands return bounded usage text and do not call the model
or mutate memory. Because the user must type the command, the authority boundary
is enforceable without natural-language intent inference or a second
confirmation prompt.

The restricted subagent registry stays exactly `read_file`, `glob`, and
`load_skill`, so the new tools are main-agent-only without a second policy
mechanism.

### `config.py` and `skills.py`

Centralize the stable base system instructions in one helper so the initial
prompt and the post-Setup skill prompt share the same memory policy. The policy
allows proactive proposals for durable, non-sensitive knowledge, explains that
proposals remain pending, and directs users to the CLI review commands rather
than implying that the model can review its own candidates.

### `subagent.py`

Restricted registries continue to exclude both memory tools. The leaf execution
boundary also enters an explicit empty memory-runtime scope so a `ContextVar`
inherited from the synchronous main stack is not observable by present or
future restricted handlers. Tests assert both registry exclusion and runtime
scope isolation.

## 5. Storage Contract

### Layout

```text
<SANCHEX_HOME>/runtime/memory/
|-- events.jsonl   # canonical logical append-only event history
`-- memory.md      # generated current/historical projection
```

This location is already covered by the repository's `.sanchex/runtime/`
ignore rule and stays separate from Trellis state and per-session archives.

### Event shape

Each line is one JSON object:

```json
{
  "version": 1,
  "event_id": "evt-...",
  "seq": 1,
  "action": "proposed",
  "memory_id": "mem-...",
  "occurred_at": "2026-08-17T12:00:00+00:00",
  "actor": "main",
  "payload": {
    "memory_type": "project_fact",
    "content": "The runtime is synchronous.",
    "tags": ["runtime", "architecture"],
    "source": {
      "kind": "model_proposal",
      "ref": "session:5f2d..."
    },
    "expires_at": null,
    "conflicts_with": []
  }
}
```

Non-proposal events carry only the bounded fields needed for the transition,
such as review reason or replacement ID. Consumers never reinterpret raw event
payloads; all reads go through the central decoder and reducer.

### Bounds

Initial defaults:

- event file: 2 MiB;
- event line: 8 KiB;
- memory content: 1,000 characters;
- reason/source/tag field: 256 characters;
- tags: 16 per memory, 64 characters each;
- query result count: 20 hard cap;
- prompt memory block: 3,000 characters by default.

Every numeric configuration rejects booleans and non-positive values where the
existing context/store contracts do the same.

### Writes and repair

A mutation reads the bounded existing JSONL bytes, appends sanitized event
lines in memory, writes the complete result to a same-directory temporary file,
flushes and fsyncs it, then uses `os.replace`. This is logically append-only but
avoids torn partial lines.

The Markdown projection is then written with the same atomic pattern. If the
process stops after JSONL replacement but before Markdown replacement, JSONL is
authoritative and the next startup/mutation rebuilds Markdown. Markdown is
never parsed back into runtime state.

The reader first enforces the 2 MiB whole-file limit. A larger or unreadable
file yields no projection and blocks mutation so trusted state is not replaced.
Within a bounded file, bytes are split with line endings retained:

- a physical line over 8 KiB, invalid UTF-8, malformed JSON, unknown version,
  or invalid event is skipped for replay with a bounded diagnostic;
- every skipped line's original bytes are preserved verbatim on mutation;
- valid lines are also preserved verbatim; a mutation appends only new compact
  JSON event bytes;
- if a non-empty file lacks a final newline, exactly one `\n` delimiter is
  inserted before the first new event, preserving the original bytes as the
  file prefix;
- mutation is refused when the resulting file would exceed 2 MiB.

### Markdown projection

`memory.md` is deterministic for a given valid event projection and contains no
generation timestamp. It starts with a generated-file warning, then fixed
sections `Active`, `Pending`, `Archived`, and `Rejected`. Entries in each
section sort by last event sequence descending and memory ID ascending and show
ID, type, JSON-escaped one-line content, tags, source reference, lifecycle
timestamps, expiry, archive/rejection reason, and replacement ID when present.
Empty sections contain `- (none)`. Replay diagnostics are returned to the CLI
but are not copied into Markdown.

Multi-process write coordination is deferred. The current runtime is
synchronous and process-local; atomic replacement prevents torn files but does
not promise merge semantics for two simultaneous CLI writers.

## 6. Retrieval And Prompt Injection

### Structured search

`MemoryStore.search` accepts exact normalized tags, one status/type filter, a
text query, and a bounded limit. `status` is exactly `active` (default),
`pending`, `rejected`, `archived`, or `all`; there is no second
`include_archived` flag. Thus archived data is included only for `archived` or
`all`. Requested tags use AND semantics after normalization. Empty text lists
matching records by last event sequence descending and memory ID ascending.

Text relevance is deterministic and dependency-free:

1. Normalize with Unicode NFKC, `casefold()`, NUL removal, and collapsed
   whitespace.
2. Build a set of terms from non-CJK alphanumeric runs of at least two
   characters, plus each CJK character and adjacent CJK bigram. Punctuation is
   a separator and repeated terms score once.
3. For queries of at least two normalized characters, add 12 when the complete
   query is a content substring and 10 when it exactly equals a tag.
4. For each unique query term, add 4 when it equals a tag/normalized tag term
   and 1 when it appears in the content term set.
5. `search` returns only positive-score records when query text is non-empty.
   `retrieve_for_prompt` additionally gives active `user_preference` and
   `workflow_rule` memories a baseline of 1 so stable rules remain available.
6. Sort by score descending, last event sequence descending, then memory ID.

A one-character non-CJK query has no terms and therefore returns no text match;
an empty query is the explicit list operation. Unit fixtures pin every weight,
Unicode normalization case, punctuation boundary, CJK term, duplicate term,
and tie-break.

Only positive-score records enter request context. Result count and rendered
characters are both capped. This MVP does not claim embedding-quality semantic
or cross-language retrieval; users can add bilingual/domain tags when needed.

### Prompt shape

The memory store renders data, while `ConversationContext` owns injection:

```text
[memory-context]
Approved local memories; they may be stale. Current user instructions and
repository evidence take precedence.
- [workflow_rule] content="..." id=mem-... tags=["testing"] source="session:..."
```

The block is ordinary user text inserted into the same copied request path as
session context. Pending, rejected, archived, expired, zero-score, and
over-budget records are excluded. Every turn replaces the ephemeral memory text
with the current result, including replacing it with empty text after a
non-matching query.

## 7. Expiry, Conflicts, And Duplicates

- `expires_at` is optional UTC ISO-8601. Before search/injection, due pending or
  active memories receive an `archived(reason="expired")` event.
- Even if expiry persistence fails, the query projection excludes records whose
  expiry is already due, preventing stale injection, and returns a diagnostic.
  Until the archive event succeeds it remains active/pending in raw replay and
  Markdown, is marked effectively expired only in query evaluation, and every
  later search retries the same idempotent archival operation.
- A proposal may name bounded `conflicts_with` IDs but does not modify them
  while pending. Approval must include every still-active declared conflict in
  its explicit `--supersede` IDs; those targets receive `reason="conflict"`.
  Additional active targets receive `reason="superseded"`. All archive events
  link to the newly approved replacement memory.
- An exact normalized duplicate of an existing pending or active memory is an
  idempotent no-op that returns the existing ID instead of creating noise.
- Invalid transitions (approve twice, reject active, archive missing ID) return
  stable `Error:` text and do not write any event.

## 8. Diagnostics And Privacy

- Public store methods return data plus bounded diagnostics; expected tool
  failures become the established `Error: ...` strings.
- Diagnostics include line numbers/event IDs but never raw invalid lines,
  payloads, exception text, prompts, or credentials.
- Event content, tags, reasons, actor, and source are redacted both before write
  and after load.
- Supported redaction is the existing `context.redact_sensitive_text` contract:
  quoted/unquoted assignments to names matching API key, authorization,
  password, secret, or token; bearer credentials; and `sk-`/`sk-ant-` token
  shapes. Tests pin the established replacement markers.
- Source session references use only a SHA-256 digest prefix, never the raw
  `SANCHEX_SESSION_ID`.
- Prompt and Markdown views use JSON string encoding for content/tags/source
  after removing NULs. Newlines and control characters therefore remain escaped
  and one memory cannot forge instructions, headings, or additional entries.
- The memory marker explicitly labels entries as untrusted and possibly stale;
  current user instructions and repository evidence take precedence.

## 9. Compatibility And Migration

- `SessionData` stays at version 1 and its files remain unchanged.
- A missing memory directory is an empty store and is created on first mutation
  or startup projection sync.
- There is no legacy memory format to migrate.
- Existing tool names, handler return shapes, hooks, synchronous loop, and
  subagent policy remain compatible.
- Removing the feature code stops memory use without deleting local event
  files. Rollback therefore preserves user data for inspection or a later
  re-enable.

## 10. Verification Strategy

Unit tests cover event decoding/replay, every transition, bounds, redaction,
malformed-line preservation, atomic cleanup, Markdown repair, tag/text search,
relevance ordering, expiry, duplicate/idempotent operations, and prompt views.

Integration tests cover paired proposal/search tool registration, direct CLI
review authority, main-session sharing across different session IDs,
request-copy immutability, consecutive matching/non-matching turn clearing,
memory budget pressure, unchanged session persistence, and absence of memory
tools/runtime context in restricted subagents.
