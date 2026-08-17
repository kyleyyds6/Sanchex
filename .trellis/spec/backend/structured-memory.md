# Structured Cross-Session Memory

## Scenario: Reviewed Local Memory With Relevant Prompt Injection

### 1. Scope / Trigger

Use this contract whenever code changes `sanchex.memory`, either memory tool,
an exact `/memory` command, the `<SANCHEX_HOME>/runtime/memory` layout, or the
`[memory-context]` request block. The feature persists concise durable knowledge
across CLI sessions without treating chat history, raw tool output, or model
inference as automatically trusted memory.

### 2. Signatures

```python
MemoryStore(root).propose(
    memory_type, content, tags=None, *, actor="main",
    source_ref="session:unknown", expires_at=None, conflicts_with=None,
) -> MemoryResult
MemoryStore(root).approve(memory_id, *, supersedes=None, actor="main") -> MemoryResult
MemoryStore(root).reject(memory_id, *, reason="rejected by user", actor="main") -> MemoryResult
MemoryStore(root).archive(memory_id, *, reason="archived by user", actor="main") -> MemoryResult
MemoryStore(root).search(
    query="", *, tags=None, status="active", memory_type=None, limit=20,
) -> MemoryResult
MemoryStore(root).retrieve_for_prompt(query, *, limit=8) -> MemoryResult
MemoryStore.render_prompt(records, *, max_chars=3_000) -> str
MemoryStore.sync_markdown() -> MemoryResult
```

Model tools:

```text
memory_propose(memory_type, content, tags, expires_at?, conflicts_with?)
memory_search(query?, tags?, status?, limit?)
```

Direct CLI commands:

```text
/memory pending [--tag TAG ...]
/memory search QUERY [--tag TAG ...] [--status active|pending|rejected|archived|all]
/memory approve ID [--supersede ID ...]
/memory reject ID [--reason TEXT]
/memory archive ID [--reason TEXT]
```

### 3. Contracts

- `events.jsonl` is authoritative. `memory.md` is a deterministic generated
  projection and is repaired from JSONL at startup; it is never parsed into
  runtime state.
- `models.py`, `runtime.py`, `codec.py`, and `projection.py` own stable pure
  concerns. `MemoryStore` remains the deep facade for JSONL replay and atomic
  lifecycle mutations; do not expose a half-replayed or half-committed state
  merely to split the file further.
- Both files live under `<SANCHEX_HOME>/runtime/memory/`. Memory is shared by
  CLI sessions using the same Sanchex home and is not stored in session JSON.
- Memory types are exactly `user_preference`, `project_fact`,
  `technical_decision`, and `workflow_rule`. Lifecycle states are `pending`,
  `active`, `rejected`, and `archived`; events are `proposed`, `approved`,
  `rejected`, and `archived`.
- Each projection record retains `origin_event_id` and `last_event_id` so a
  human or tool can trace it back to the canonical event history.
- Model proposals are always pending. The handler stamps
  `source.kind="model_proposal"` and a one-way session hash. The model cannot
  provide provenance or call review mutations.
- Only exact main-CLI commands approve, reject, archive, or supersede. Approving
  a candidate requires every still-active declared conflict in the explicit
  supersede set; the complete archive-plus-approve event batch is one atomic
  file replacement.
- Every mutation reads the bounded source bytes, preserves every existing raw
  line verbatim, appends compact sanitized events in memory, flushes/fsyncs a
  same-directory temporary file, and uses `os.replace`. There is no promised
  multi-process merge behavior.
- Whole-file size is 2 MiB, a physical event line is 8 KiB, content is 1,000
  characters, tags are at most 16 of 64 characters each, result count is at
  most 20, and model/tool output remains bounded.
- Replay accepts strictly increasing sequences and unique event IDs. Invalid
  UTF-8, blank/malformed/oversized lines, unknown versions/actions, duplicate or
  out-of-order events, and invalid transitions are skipped with bounded
  diagnostics but preserved byte-for-byte for later mutation.
- Due pending or active records receive an `archived(reason="expired")` event
  before search. If that write fails, they are still excluded from the current
  result and the diagnostic is returned so a later call can retry.
- Search applies NFKC, NUL removal, `casefold`, and whitespace collapse. It uses
  non-CJK alphanumeric runs of length two or more plus CJK unigrams/bigrams.
  Exact content substring scores 12, exact tag scores 10, each unique tag term
  scores 4, and each unique content term scores 1. Prompt retrieval adds a
  baseline 1 for preferences and workflow rules. Sort by score descending,
  last sequence descending, then memory ID.
- Empty and whitespace-only search text list matching records. Non-empty search
  text returns only positive-score records. Requested normalized tags use AND
  semantics. Archived records appear only for status `archived` or `all`.
- Prompt memory is ordinary, JSON-quoted, untrusted user text. Current user
  instructions and repository evidence take precedence. Every outer turn
  replaces the block, including clearing it on zero matches.
- Content, tags, actor, source, and reasons are bounded and redacted before
  write and again during replay. Never persist raw prompts, full files, shell or
  tool output, secrets, or subagent transcripts.
- Restricted subagents receive neither memory tool and run with both the memory
  `ContextVar` and any supplied context block temporarily isolated.

### 4. Validation & Error Matrix

| Condition | Required behavior |
| --- | --- |
| Unknown type/status, malformed ID/tag/timestamp, invalid limit | Return bounded `MemoryResult.error`; do not mutate JSONL. |
| File exceeds 2 MiB or cannot be read | Return a fixed read-only error and never replace the source. |
| Existing physical line is invalid or over 8 KiB | Skip replay, return a bounded line diagnostic, preserve its original bytes on mutation. |
| Appended event or resulting file exceeds its cap | Refuse the mutation and leave source bytes unchanged. |
| Duplicate normalized pending/active proposal | Return the existing record with `changed=False`; append no event. |
| Approval omits a still-active declared conflict | Return an error; append no archive or approval event. |
| Supersede target is missing, non-active, or is the candidate itself | Return an error; leave every target unchanged. |
| Review repeats its already-reached terminal state | Return the record with `changed=False`; append no event. |
| Expiry archive write fails | Exclude the effectively expired record, return a diagnostic, leave persisted status unchanged for retry. |
| Markdown write fails after JSONL succeeds | Keep the authoritative JSONL mutation and return a diagnostic; repair on next sync/startup. |
| Memory tool runs outside a main-session runtime | Return structured bounded error JSON and do not access a store. |
| `/memory` quoting, command, or arguments are invalid | Print bounded usage; do not invoke hooks, history, or the model. |

### 5. Good / Base / Bad Cases

- Good: the model proposes a tagged technical decision, the user approves it
  with explicit conflict replacements, a later session retrieves it for a
  related request, and an unrelated next turn clears the block.
- Base: an empty store creates deterministic Markdown with four empty sections;
  ordinary requests receive no memory marker.
- Bad: exposing an approval tool to the model, trusting a model-supplied session
  source, parsing `memory.md`, dropping malformed JSONL lines during append,
  injecting pending/expired records, or retaining a previous turn's matches.

### 6. Tests Required

- `tests/test_memory_store.py`: every type and transition, deep immutable public
  events, idempotence, conflict batches, expiry success/failure, exact scoring
  and tie order, whitespace/CJK/NFKC cases, malformed-byte preservation,
  file/event caps, redaction, Markdown repair, atomic cleanup, and output bounds.
- `tests/test_tools.py`: schema/handler alignment, proposal/search-only surface,
  runtime-stamped source, structured no-runtime failure, and absence of review
  handlers.
- `tests/test_context.py`: marker placement, total budget, redaction,
  caller-history immutability, non-persistence, and consecutive-turn clearing.
- `tests/test_main_session.py`: direct command parsing, no model invocation for
  review, shared store across sessions, relevant injection, startup repair, and
  bounded corrupt-line diagnostics.
- `tests/test_subagent_context.py`: memory tools excluded and both runtime and
  context memory hidden during the leaf call then restored afterward.

Run `python -m unittest discover -s tests -p "test*.py" -v` from the root.

### 7. Wrong vs Correct

Wrong: let the model review its own candidate or persist memory prompt text in
the session archive.

```python
TOOL_HANDLERS["memory_approve"] = store.approve
summary, events, memory_text = context.export_state()
```

Correct: expose proposal/search only, perform review in the CLI, and inject a
fresh ephemeral block for each ordinary turn.

```python
handled, output = _execute_memory_command(store, query)
if not handled:
    result = store.retrieve_for_prompt(query)
    context.set_memory_context(store.render_prompt(result.records))
    agent_loop(history, context=context, tools=tools, handlers=handlers)
```
