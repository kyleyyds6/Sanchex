# Structured Cross-Session Memory

## Goal

Give Sanchex durable, local memory that survives CLI sessions so useful user
preferences, project facts, technical decisions, and workflow rules do not
depend on the chat transcript remaining in context.

The system must keep human control over what becomes trusted memory, preserve
where each memory came from, and inject only the small subset relevant to the
current request.

## Background

- The current runtime persists only a bounded conversation summary and
  metadata-only file events in a per-session JSON archive.
- There is no structured memory schema, tag search, review queue, conflict
  handling, or cross-session relevance retrieval.
- Sanchex runtime state belongs under `SANCHEX_HOME` (default `.sanchex`) and
  must not write new state into Trellis-owned `.trellis` paths.
- Existing context and privacy contracts forbid persisting raw conversation
  history, full prompts, model responses, file bodies, edit text, shell output,
  or subagent task/output bodies.

## Requirements

### R1. Memory classes

The memory model must distinguish exactly these durable classes:

- user preference;
- project fact;
- technical decision;
- workflow rule.

Each item must have a stable ID, bounded content, normalized tags, lifecycle
status, creation/update timestamps, and source provenance.

### R2. Local dual-format persistence

Memory must be stored locally under the configured Sanchex home using JSONL as
the machine-readable source of truth and Markdown as a human-readable view.
Writes must be bounded, validated, crash-safe, and confined to the configured
store root.

### R3. Source tracking

Every candidate and approved memory must retain bounded source metadata that
lets a user trace why it exists without storing the raw prompt or transcript.
Derived records must retain the originating memory/event ID.

### R4. Candidate review

The model may proactively propose durable knowledge during the normal tool loop
without making a separate extraction request. Every proposal must enter a
pending candidate state. Pending candidates must not be injected as trusted
memory. Approval, rejection, and manual archival must be available only through
explicit main-CLI `/memory` commands, not model-callable tools. A user must be
able to list, approve, reject, or archive candidates, and review actions must be
auditable and idempotent.

### R5. Tag and text retrieval

The system must support normalized exact-tag filtering and bounded text search,
with deterministic ordering and an explicit option to include archived items.
Malformed records must not make the entire store unreadable.

### R6. Conflict, supersession, and expiry

Conflicting or expired active memories must be moved out of the active set
without destructive deletion. The archive must record the reason and any
replacement/superseding memory ID so history remains explainable. A candidate
that declares conflicts cannot be approved until every still-active conflict is
explicitly resolved by the approving command.

### R7. Request-relevant prompt injection

Before each main-agent request, retrieve only approved, active memories relevant
to the latest user request. Inject them as bounded ordinary user text, never as
fabricated assistant or tool-result messages. Retrieval must respect the
existing request budget and must not mutate caller-owned history.

### R8. Session and agent boundaries

Structured memory must be shared across main CLI sessions within the same
configured Sanchex workspace. Existing session summary recovery must continue
to work unchanged. Restricted subagents must not automatically inherit or gain
write access to the memory store.

### R9. Privacy and trust boundary

All persisted and loaded memory fields must be length-bounded, validated, and
redacted for supported credential shapes. Loading must treat local files as
untrusted. Raw prompts, responses, file bodies, tool output, environment data,
and credentials are forbidden memory payloads.

### R10. Compatibility and operability

The feature must preserve the synchronous runtime and current tool protocol.
Missing memory files must behave as an empty store; corrupt or unsupported data
must yield bounded diagnostics and must not silently replace trusted state.

## Acceptance Criteria

- [x] AC1: A candidate in each R1 class round-trips through JSONL and appears in
  the Markdown view with the same ID, status, tags, and bounded provenance.
- [x] AC2: Pending and rejected candidates are never returned by the default
  active-memory query or injected into a model request.
- [x] AC3: The model can create a pending proposal during its normal tool loop
  without an additional model request, but it has no tool capable of approving,
  rejecting, or manually archiving memory.
- [x] AC4: Review operations are idempotent and preserve an auditable event
  history; explicit `/memory` commands enforce user authority and unrelated
  memories remain unchanged in the replayed projection.
- [x] AC5: Exact tag and bounded text queries return deterministic results and
  can opt into archived records.
- [x] AC6: Superseding, conflicting, or expiring a memory removes it from the
  active projection while retaining its reason and relationship in history.
- [x] AC7: Two different `SANCHEX_SESSION_ID` values under one configured
  `SANCHEX_HOME` can retrieve the same approved memory.
- [x] AC8: Prompt assembly injects only relevant approved active memories,
  remains within its configured memory budget, and leaves the original message
  list unchanged.
- [x] AC9: Malformed JSONL lines, invalid fields, path traversal attempts,
  oversized values, and supported secret shapes are safely rejected, skipped,
  bounded, or redacted with stable diagnostics.
- [x] AC10: Existing session recovery, legacy session read-only migration,
  context budgeting, and restricted-subagent tests continue to pass.
- [x] AC11: The full repository unittest suite passes.

## Out Of Scope

- Cloud sync, remote databases, embeddings, or vector databases.
- Cross-project/global user identity and synchronization outside one configured
  `SANCHEX_HOME` workspace.
- Persisting raw chat transcripts or reconstructing past conversations.
- Automatic memory access for restricted subagents.
- Async workers, background queues, or a migration of the synchronous agent
  loop.
