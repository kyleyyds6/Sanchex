# Planning Review: Structured Cross-Session Memory

## Review Method

Two independent read-only reviews compared `prd.md`, `design.md`, and
`implement.md` with the repository's runtime, context, tool, privacy, and test
contracts. Findings were verified against the cited artifact sections before
the planning documents were revised.

## Resolved Findings

- **Review authority**: prompt wording was not enforceable. Review mutations
  now exist only as direct main-CLI `/memory approve|reject|archive` commands;
  the model has only proposal and search tools.
- **Conflict semantics**: approval now requires every still-active declared
  conflict in the explicit supersession set and emits linked archive events
  using `conflict` or `superseded` reasons.
- **Archive search**: one `status` enum defines `active` (default), `pending`,
  `rejected`, `archived`, and `all`; there is no ambiguous second flag.
- **Replay safety**: event/sequence uniqueness, gaps, ordering, proposal
  identity, missing targets, invalid transitions, unknown versions/actions, and
  stable skip diagnostics are specified.
- **Malformed JSONL**: file-limit precedence, per-line byte handling, invalid
  UTF-8, oversized lines, missing final newlines, byte preservation, and
  append-limit refusal are specified.
- **Expiry**: query-time effective expiry excludes stale entries even when
  archival persistence fails; later searches retry the idempotent archive.
- **Retrieval**: normalization, token construction, fixed weights, baselines,
  empty/one-character behavior, and tie ordering are normative and testable.
- **Privacy**: supported credential patterns are tied to the existing redaction
  function; source kind is handler-derived; prompt/Markdown values use JSON
  string encoding.
- **Markdown projection**: section order, entry ordering, fields, empty
  sections, and deterministic regeneration are specified.
- **Cross-turn/runtime leakage**: main always replaces ephemeral memory context,
  including empty results, and subagent execution explicitly clears inherited
  memory runtime scope.
- **Migration wording**: compatibility refers to legacy session migration; no
  legacy memory format exists.

## Rejected Finding

One review looked for a task-local `CONTEXT.md`. The domain-modeling skill
requires a root context glossary for this single-context repository, and the
resolved terms are correctly stored at repository-root `CONTEXT.md`; no
task-local duplicate is needed.
