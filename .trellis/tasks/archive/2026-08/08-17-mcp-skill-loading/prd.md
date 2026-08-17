# MCP and Skill Loading

## Goal

Give Sanchex two discoverable extension mechanisms without unbounded prompt
growth:

1. Connect to configured external MCP servers, discover and invoke their tools,
   and enforce bounded connection and invocation time.
2. Index local `SKILL.md` metadata and load selected instructions on demand
   instead of injecting every manifest body into the base system prompt.

The outcome is a coding agent that can gain tools and reusable operating
instructions without core-code edits while retaining predictable context,
failure, and startup behavior.

## Background and Constraints

- Sanchex is a synchronous Python 3.10+ runtime. `agent.agent_loop` receives
  tool schemas and synchronous handlers by dependency injection; this task
  preserves that interface (`.trellis/spec/backend/runtime-architecture.md`,
  `agent.py:748`).
- Built-in schemas and handlers are paired static registries at `tools.py:128`
  and `tools.py:204`. Duplicate names otherwise overwrite when the execution
  state builds its schema map (`agent.py:285`).
- The repository has no MCP implementation or dependency. The official MCP
  Python SDK v2 supports Python 3.10+, stdio, Streamable HTTP, async lifecycle,
  and per-request read timeouts; it must remain behind a synchronous adapter.
- Existing skill behavior already keeps manifest bodies out of the base prompt:
  discovery is at `skills.py:54`, catalog formatting at `skills.py:79`, prompt
  assembly at `skills.py:97`, and the `load_skill` tool at `tools.py:161`.
- Existing discovery scans only `<WORKDIR>/skills`; a read failure aborts setup
  and duplicate names overwrite (`skills.py:54`, `hooks.py:39`). The repository
  also contains 12 shared skills under `.agents/skills` and duplicate platform
  copies under `.claude/skills` and `.cursor/skills`, so recursive scanning is
  not acceptable.
- Restricted subagents intentionally expose only `read_file`, `glob`, and
  `load_skill`; they must not inherit MCP tools (`subagent.py:16`).
- Tool success output is normally bounded to 12,000 characters, so a skill
  larger than one result must use explicit continuation rather than silent
  generic truncation (`context.py:13`, `agent.py:652`).

## Requirements

### MCP

- `MCP-1`: Read optional MCP configuration from
  `<SANCHEX_HOME>/mcp.json` using a top-level `mcpServers` object. Support both
  stdio and Streamable HTTP, including per-server connect and tool-call timeout
  control.
- `MCP-2`: Discover reachable servers' tools and expose each as the stable,
  model-safe name `mcp__<server_id>__<tool_name>`. Reject normalized collisions
  or invalid schemas with bounded diagnostics; never replace a built-in or
  previously registered tool silently.
- `MCP-3`: Route a model-selected MCP tool through the existing synchronous
  schema validation and hook lifecycle, call the correct server/wire name, and
  return bounded text through the existing tool-result contract.
- `MCP-4`: Use resilient lifecycle semantics. A missing config disables MCP
  without warning; a globally invalid config disables MCP with a bounded
  diagnostic; an invalid, unreachable, or timed-out server/tool is isolated
  while healthy extensions and built-ins continue.
- `MCP-5`: Convert configured invocation expiry to the existing structured
  retryable `timeout` result and other server/protocol failures to the existing
  `tool_error` result. Shutdown must be idempotent and must not wait forever for
  an external server.

### Skills

- `SKILL-1`: Scan sorted immediate `<root>/<skill>/SKILL.md` entries from these
  de-duplicated roots in order: `<WORKDIR>/skills`,
  `<WORKDIR>/.agents/skills`, then paths declared through
  `SANCHEX_SKILL_DIRS`. Relative configured roots resolve from `WORKDIR`; do not
  implicitly scan `.claude/skills`, `.cursor/skills`, or the whole workspace.
- `SKILL-2`: Keep a complete in-memory metadata index while placing only a
  bounded preview in the base system prompt. Provide a bounded, searchable,
  paged `list_skills` main-agent tool for entries outside the preview.
- `SKILL-3`: Preserve `load_skill(name)` compatibility and allow an optional
  continuation offset so every selected manifest can be retrieved without
  silent head/tail loss.
- `SKILL-4`: Isolate absent, malformed, and unreadable entries. Resolve exact
  duplicate identities by first-discovered root order (`skills/` before
  `.agents/skills`, then configured extras), skip later entries, and emit a
  bounded diagnostic instead of overwriting.

### Compatibility, Safety, and Tests

- `COMPAT-1`: Keep `agent_loop` synchronous and dependency-injected, preserve
  built-in registry behavior, and preserve no-extension startup when no MCP
  config or skill directories exist.
- `COMPAT-2`: Keep restricted subagent allowlists unchanged; MCP tools and the
  new main-agent skill-listing tool are not inherited implicitly.
- `SAFE-1`: Diagnostics and tool logging must not expose environment/header
  values, credentials, raw arguments, prompts, binary MCP bodies, or unbounded
  external exception text. The local `.sanchex/mcp.json` path must be ignored by
  Git.
- `TEST-1`: Cover the behavior with deterministic standard-library `unittest`
  tests using fake clients/connectors and fake time; no live third-party MCP
  server or real timeout sleep is allowed.

## Acceptance Criteria

- [x] `AC-1 / MCP-1`: A secret-free stdio entry and a Streamable HTTP entry in
      `mcp.json` are both accepted, while a missing file leaves the built-in
      registries unchanged without a diagnostic.
- [x] `AC-2 / MCP-2`: Healthy discovered tools produce aligned schema/handler
      snapshots with deterministic namespaced names; invalid or colliding tools
      cannot overwrite another entry.
- [x] `AC-3 / MCP-3`: A model tool call reaches the owning server under its
      original wire name and returns normalized text through the normal ReAct
      loop and hooks.
- [x] `AC-4 / MCP-4, MCP-5`: Config errors, one unavailable server, one stalled
      discovery, one stalled invocation, and one runtime disconnect are bounded
      and isolated. Invocation expiry yields structured code `timeout`; other
      MCP failures yield `tool_error`; CLI shutdown remains bounded.
- [x] `AC-5 / SKILL-1, SKILL-4`: Skills from all supported roots appear in
      deterministic order; missing/unreadable entries are isolated; duplicate
      identities keep the first root's manifest and report the skipped copy.
- [x] `AC-6 / SKILL-2`: Base prompt skill content remains below a fixed catalog
      budget regardless of installed skill count/body size, and `list_skills`
      can search and page through the complete metadata index.
- [x] `AC-7 / SKILL-3`: `load_skill(name)` returns a fitting manifest unchanged;
      a larger manifest exposes explicit continuation offsets that allow its
      full content to be reconstructed without generic truncation.
- [x] `AC-8 / COMPAT-1, COMPAT-2, SAFE-1`: Existing built-ins, session behavior,
      and restricted subagent registries remain compatible, and focused tests
      prove that diagnostics/logs omit configured secret values.
- [x] `AC-9 / TEST-1`: The authoritative command passes:
      `python -m unittest discover -s tests -p "test*.py" -v`.

## Out of Scope

- Hosting Sanchex as an MCP server.
- Legacy HTTP+SSE, MCP resources, prompts, sampling, elicitation, live tool-list
  notifications, periodic refresh, automatic reconnect, or OAuth orchestration.
- Remote skill registries, downloads, automatic updates, or activation by raw
  user-text matching.
- Exposing arbitrary MCP tools or `list_skills` to restricted subagents.
- A graphical MCP/skill management interface or migration of `agent_loop` to
  async.

## Planning Status

- Product decisions are resolved; no blocking questions remain.
- Technical design is recorded in `design.md`.
- Ordered execution and validation steps are recorded in `implement.md`.
