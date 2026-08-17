# Structured Cross-Session Memory Implementation Plan

## Preconditions

- Review and approve `prd.md` and `design.md`.
- Keep the unrelated `.trellis/tasks/08-17-mcp-skill-loading/` work untouched.
- Preserve the synchronous runtime and current restricted-subagent allowlist.

## Implementation Checklist

### 1. Add the structured memory core

- [x] Create `memory_store.py` with public records, limits, validators, tag and
  timestamp normalization, event decoding, and the exhaustive event reducer.
- [x] Implement atomic logical append, malformed-line preservation, projection
  loading, Markdown rendering/synchronization, and bounded diagnostics.
- [x] Implement propose/review/archive-expired operations with transition,
  duplicate, supersession, and idempotency checks.
- [x] Implement structured filtering, deterministic relevance scoring, and
  bounded prompt rendering.
- [x] Add `tests/test_memory_store.py` covering AC1, AC2, AC4, AC5, AC6, and
  the persistence/privacy portions of AC9.
- [x] Gate 1: reducer, read/write round trip, malformed-line matrix, and
  deterministic Markdown/search fixtures pass before any runtime wiring.

### 2. Add model-facing memory tools and policy

- [x] Add matched `memory_propose` and `memory_search` schemas and handlers in
  `tools.py`; do not expose review mutations to the model.
- [x] Stamp source provenance in the handler/runtime boundary instead of
  accepting a raw source/session reference from the model.
- [x] Centralize the base system prompt in `config.py` and reuse it from
  `skills.py`; document proactive pending proposals and direct CLI review.
- [x] Extend `tests/test_tools.py` and `tests/test_skills.py` for schemas,
  handler shapes, policy text, failures, bounds, and unchanged restricted
  allowlists.
- [x] Gate 2: the model can propose/search but no registered model tool can
  approve, reject, or archive a memory.

### 3. Add bounded request injection

- [x] Extend `ContextBudget` and `ConversationContext` with ephemeral bounded
  memory text and a `[memory-context]` request block.
- [x] Update budget reservation and context shrinking while preserving the
  current mandatory-message and tool-pair rules.
- [x] Ensure `export_state()` remains exactly summary plus file events.
- [x] Extend `tests/test_context.py` for relevance block placement, redaction,
  immutability, over-budget behavior, non-persistence, and clearing after a
  matching turn followed by a non-matching turn.
- [x] Gate 3: all original context retention tests plus the new memory budget
  tests pass before CLI integration.

### 4. Wire the main CLI lifecycle

- [x] Construct and synchronize the workspace memory store under
  `<SANCHEX_HOME>/runtime/memory`.
- [x] Enter the hashed session-source runtime scope around main-agent turns.
- [x] Parse and execute exact `/memory pending|search|approve|reject|archive`
  commands before model history, including conflict/supersession validation and
  bounded usage errors.
- [x] Before each submitted request, archive/exclude due records, retrieve and
  render relevant active memory, and replace the ephemeral context block even
  when no record matches.
- [x] Extend `tests/test_main_session.py` for cross-session sharing, empty and
  corrupt-store behavior, bounded diagnostics, and unchanged legacy session
  migration.
- [x] Reset the memory runtime scope inside `subagent.execute_subagent_task` and
  confirm `tests/test_subagent_context.py` plus orchestration tests prove
  restricted agents receive no memory tools, store scope, or inherited memory
  context.
- [x] Gate 4: direct CLI review authority and two-session integration tests pass
  before the full-scope check.

### 5. Cross-layer review and documentation

- [x] Search every `ContextBudget`, `ConversationContext`, `TOOLS`,
  `TOOL_HANDLERS`, `config.SYSTEM`, and `skills.build_system` consumer for
  compatibility.
- [x] Update `.trellis/spec/backend/directory-structure.md`,
  `.trellis/spec/backend/runtime-architecture.md`, and
  `.trellis/spec/backend/context-management.md` with the final durable-memory
  contract if implementation confirms the design.
- [x] Verify JSONL event readers consume the shared decoder/reducer rather than
  parsing payload fields locally.

## Validation Commands

Focused checks while implementing:

```text
python -m unittest discover -s tests -p "test_memory_store.py" -v
python -m unittest discover -s tests -p "test_context.py" -v
python -m unittest discover -s tests -p "test_tools.py" -v
python -m unittest discover -s tests -p "test_main_session.py" -v
python -m unittest discover -s tests -p "test_subagent_context.py" -v
```

Final repository check:

```text
python -m unittest discover -s tests -p "test*.py" -v
```

No lint, formatter, type-check, coverage, pytest, or CI command is configured in
this repository; do not claim those checks.

## Risk And Rollback Points

- `memory_store.py`: event decoding/replay and atomic write code are the highest
  data-integrity risk. Stop if mutation can drop malformed or unrelated lines.
- `context.py`: stop if the latest user prompt or complete tool exchange can be
  displaced by memory context, or if caller-owned messages are mutated.
- `tools.py`: stop if schemas/handlers diverge or restricted subagents inherit a
  memory tool.
- `main.py`: stop if a model-callable path can perform review mutations or a
  `/memory` command reaches model history.
- `config.py` / `skills.py`: stop if Setup and non-Setup prompts receive
  different memory policies or tests leak mutable global prompt state.
- Rollback removes runtime wiring and tools but leaves
  `<SANCHEX_HOME>/runtime/memory/events.jsonl` untouched for recovery.

## Review Gates

- [x] Every PRD acceptance criterion is mapped to at least one assertion.
- [x] JSONL remains authoritative and Markdown can be regenerated after an
  interrupted projection write.
- [x] Pending/rejected/archived/expired records cannot enter prompt context.
- [x] Review state changes exist only behind explicit direct CLI commands and
  valid reducer transitions; no model tool has equivalent authority.
- [x] Full unittest discovery passes with no unrelated task files included.
