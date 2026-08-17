# MCP and Skill Loading Design

## 1. Overview

This change adds two extension paths without changing the synchronous
`agent_loop` interface:

- a new `mcp_runtime.py` module owns MCP configuration, SDK adaptation,
  connection lifecycle, discovery, namespacing, invocation, timeout handling,
  result conversion, and shutdown;
- the existing `skills.py` module expands from one fixed root to an ordered
  multi-root index while keeping full skill instructions out of the base
  system prompt.

The main CLI remains the composition root. It receives one merged snapshot of
built-in and MCP tool schemas/handlers, then passes that snapshot to
`agent_loop` exactly as it does today. Restricted subagents continue to build
their explicit allowlisted registries from built-in tools only.

## 2. Module Interfaces

### 2.1 MCP Runtime

`mcp_runtime.py` is a deep module. Its caller-facing interface is intentionally
small:

```python
with MCPRuntime.load(
    base_tools=TOOLS,
    base_handlers=TOOL_HANDLERS,
    config_path=config.mcp_config_path(),
) as runtime:
    for diagnostic in runtime.diagnostics:
        print(diagnostic)
    agent_loop(
        history,
        tools=runtime.tools,
        handlers=runtime.handlers,
        ...,
    )
```

Interface guarantees:

- `tools` and `handlers` are aligned snapshots containing all built-ins plus
  successfully discovered MCP tools.
- Missing configuration produces a disabled runtime with unchanged built-ins
  and no diagnostic.
- Expected config, connection, discovery, protocol, and timeout failures are
  isolated and represented as bounded diagnostics or `Error: ...` handler
  text; they do not escape into the CLI.
- `close()` and context-manager exit are idempotent and bounded.
- A handler remains synchronous even though its owning SDK session is async.

The implementation hides a single daemon thread with one asyncio event loop.
Each configured server owns an independent SDK session/context and an
asyncio lock on that loop. A production SDK connector and a fake test connector
share a private connection-factory seam; callers do not learn SDK types.

### 2.2 Skill Index

`skills.py` keeps its existing public behavior and adds bounded discovery:

```python
setup_skills() -> tuple[str, ...]             # bounded diagnostics
list_skills(query="", offset=0, limit=20) -> str
load_skill(name, offset=0) -> str
```

`load_skill(name)` remains backward compatible. Manifests that fit within one
tool-output chunk are returned unchanged. Larger manifests return a bounded
chunk plus an explicit `next_offset`; repeated calls can retrieve every byte
without relying on the generic head/tail truncator.

The model gets:

- a bounded catalog preview in `config.SYSTEM`;
- a new `list_skills` tool for searching/paging the complete metadata index;
- the existing `load_skill` tool, extended with optional `offset`.

`list_skills` is available to the main agent. The restricted subagent allowlist
remains unchanged in this task.

## 3. Configuration Contracts

### 3.1 MCP Configuration

The default path is `<SANCHEX_HOME>/mcp.json`, resolved by
`config.mcp_config_path()`. A missing file disables MCP cleanly. The file uses
a top-level `mcpServers` object and preserves declaration order:

```json
{
  "mcpServers": {
    "local-files": {
      "transport": "stdio",
      "command": "python",
      "args": ["server.py"],
      "cwd": ".",
      "env": {"API_TOKEN": "${LOCAL_API_TOKEN}"},
      "connectTimeoutSeconds": 10,
      "toolTimeoutSeconds": 60
    },
    "remote-search": {
      "transport": "streamable-http",
      "url": "https://example.test/mcp",
      "headers": {"Authorization": "Bearer ${SEARCH_TOKEN}"},
      "connectTimeoutSeconds": 10,
      "toolTimeoutSeconds": 60
    }
  }
}
```

Compatibility rules:

- `transport` may be omitted when exactly one of `command` or `url` identifies
  the transport.
- stdio accepts `command`, optional string-array `args`, optional string-map
  `env`, optional workspace-relative/absolute `cwd`, and timeouts.
- Streamable HTTP accepts `url`, optional string-map `headers`, and timeouts.
- `${NAME}` expands from the process environment. A missing referenced value
  invalidates only that server. Diagnostics never include expanded values.
- Unknown fields, mixed transport fields, non-finite/non-positive timeouts,
  unsafe server IDs, and incompatible value types invalidate only that entry.
- The runtime caps configured servers and discovered tools to fixed constants;
  overflow entries are skipped with bounded diagnostics.
- `.sanchex/mcp.json` is gitignored because it may contain local secrets. The
  README provides a secret-free example.

Default timeouts are 10 seconds for connect/discovery and 60 seconds for a tool
call. Values are configurable per server and capped at 300 seconds.

### 3.2 Skill Roots

`config.skill_roots()` returns de-duplicated resolved paths in this order:

1. `<WORKDIR>/skills`
2. `<WORKDIR>/.agents/skills`
3. entries from `SANCHEX_SKILL_DIRS`, split with `os.pathsep`

Relative configured roots resolve from `WORKDIR`. Each root scans only sorted
immediate child directories containing `SKILL.md`; the workspace is never
searched recursively and `.claude/skills` or `.cursor/skills` are not implicit.

The first exact skill identity wins. Later duplicates, unreadable files, and
invalid entries are skipped independently with bounded, path-safe diagnostics.
The existing flat frontmatter parser and directory/heading fallbacks remain
compatible.

## 4. MCP Data Flow

### 4.1 Startup and Discovery

```text
main.run_cli
  -> trigger Setup hooks (skill index/system prompt)
  -> MCPRuntime.load(base registries, mcp.json)
       -> validate config without importing/starting SDK for disabled entries
       -> start one private event-loop thread when at least one entry is valid
       -> connect each server with a bounded startup future
       -> initialize session and page through tools/list
       -> normalize each schema/name and build handler closures
       -> atomically publish copied merged registries
  -> agent_loop(runtime.tools, runtime.handlers)
```

The declared `mcp>=2,<3` and `httpx2>=2.5,<3` dependencies remain behind the
private connector. stdio uses
`StdioServerParameters` plus `stdio_client`. Streamable HTTP first enters the
client context returned by `create_mcp_http_client`, then passes that entered
client to `streamable_http_client`. One long-lived owner task per server enters
and exits the SDK `Client` and transport contexts on the same asyncio task,
avoiding AnyIO cancellation-scope violations while preserving per-server
lifecycle cleanup and wire-name isolation.

Discovery follows pagination until `next_cursor` is empty or a fixed page/tool
cap is reached. Server instructions, prompts, resources, and resource templates
are not injected or exposed in this MVP.

### 4.2 Naming and Registry Merge

Every external public name has this stable shape:

```text
mcp__<normalized_server_id>__<normalized_wire_tool_name>
```

Normalization produces a model-safe bounded identifier and uses a short hash
suffix when truncation is required. The wire name is retained separately and
is never rewritten in `tools/call`.

Before publication, the runtime rejects any normalized collision with a
built-in, another MCP public name, or another normalized tool from the same
server. It never relies on `_ExecutionState.schemas` dictionary overwrite.
Descriptions and serialized input schemas are bounded and must describe an
object input. Invalid tools are skipped without dropping the healthy server.

### 4.3 Invocation

```text
agent synchronous handler
  -> MCPRuntime invokes owning connection by public name
  -> asyncio.run_coroutine_threadsafe on the private loop
  -> per-server asyncio lock
  -> session.call_tool(wire_name, args, read_timeout_seconds=timeout)
  -> normalize CallToolResult to bounded text
  -> handler returns text to the existing ReAct execution state
```

Timeout control has two layers:

- the SDK call receives the configured read timeout;
- the synchronous future has a slightly larger bounded wait, is cancelled on
  expiry, and returns `Error: Timeout (<seconds>s)`.

`agent.py` generalizes its existing exact 120-second timeout recognition so
configured MCP timeout strings become the existing structured `timeout` code.
Other transport/protocol failures return `Error: MCP ...` and therefore become
the existing structured `tool_error` code. Exception messages, headers, env
values, arguments, and raw SDK payloads are not included.

Successful results prefer model-facing textual content. Structured JSON is
serialized when no text block exists. Binary image/audio/blob data is never
embedded in the string handler result; it is represented by bounded metadata.
SDK results with `is_error=True` become `Error: MCP ...`.

### 4.4 Shutdown

CLI exit enters the existing `finally` path, saves session context, then closes
the MCP runtime. Shutdown rejects new calls, cancels pending futures, exits each
SDK session/transport on its owner loop, stops the loop, and joins the daemon
thread with a fixed grace period. A stuck external server cannot hold process
exit indefinitely. Repeated close calls do nothing.

## 5. Skill Data Flow and Bounds

Setup reads manifests into an in-memory index but injects only a deterministic
preview. The preview is capped by both entry count and characters; descriptions
and names are individually bounded. If entries remain, the prompt reports the
remaining count and directs the model to `list_skills`.

`list_skills` applies a case-insensitive name/description query, validates
`offset`/`limit`, returns stable root/discovery order, and includes pagination
metadata. Its output remains below the normal 12,000-character tool-result cap.

`load_skill` validates the exact name and offset, returns at most one safe chunk
below that cap, and provides the next offset until complete. Unknown-skill
errors show only a bounded preview and direct the model to `list_skills`, so an
error cannot re-inject an unbounded catalog.

## 6. Failure and Diagnostic Matrix

| Condition | Observable behavior |
| --- | --- |
| MCP config missing | Built-ins only; no warning |
| MCP config unreadable/invalid JSON/top-level shape invalid | Built-ins only; one bounded diagnostic |
| One server entry invalid/unreachable/timed out | Skip that server; continue others |
| One discovered tool invalid/colliding/over cap | Skip that tool; retain other tools from server |
| MCP call timeout | Structured ReAct `timeout`, retryable once |
| MCP result has `is_error=True` | Structured ReAct `tool_error` |
| MCP transport disconnect/SDK exception | Redacted `tool_error`; CLI remains alive |
| Skill root absent | Ignore it |
| Skill unreadable/invalid | Skip entry; bounded diagnostic |
| Duplicate skill identity | First root wins; later entry skipped with diagnostic |
| Catalog exceeds preview | Prompt marker plus `list_skills` discovery path |
| Skill body exceeds one result chunk | Explicit continuation offset; no silent head/tail loss |

Operational diagnostics use existing ANSI `print` conventions at the CLI/setup
composition point. They contain server IDs, skill-relative paths, stable error
categories, and counts only. MCP tool logging shows the public tool name and
argument keys, not values, to avoid broadening the existing preview leakage.

## 7. Compatibility and Scope

- `agent_loop` remains synchronous and dependency-injected.
- `tools.TOOLS` and `tools.TOOL_HANDLERS` remain the built-in source of truth;
  dynamic MCP entries exist only in the main runtime snapshot.
- The built-in `load_skill(name)` call remains valid; `offset` is optional.
- Restricted subagent registries remain exactly as currently specified and do
  not inherit MCP tools or the new main-agent discovery tool.
- Existing no-config startup and session persistence remain unchanged.
- Live tool-list notifications, periodic refresh, automatic reconnect, MCP
  resources/prompts/sampling/elicitation, OAuth orchestration, legacy SSE, and
  hosting an MCP server are deferred.

Configured MCP servers are trusted extensions. Their calls still pass through
the existing `PreToolUse` and `PostToolUse` hooks, but this task does not add a
new per-MCP-call confirmation policy. Tool descriptions and results remain
external input and are bounded before model visibility.

## 8. Trade-offs

- A persistent background loop adds lifecycle complexity but avoids spawning a
  stdio server and renegotiating a session on every call. The async machinery
  stays behind one synchronous interface.
- One loop thread is simpler and more resource-efficient than one thread per
  server. Per-server sessions, locks, timeouts, and cancellation retain fault
  isolation for normal async transport failures.
- Always namespacing MCP tools makes names longer but keeps them stable as
  servers are added or removed.
- Skill paging adds one discovery tool but makes prompt size independent of the
  total number or size of installed manifests.

## 9. Rollback

The feature is additive. Removing `mcp_runtime.py`, its dependency/config/docs,
and the `main.py` composition restores built-in-only behavior. Skill changes
can be rolled back independently to the single-root implementation because MCP
does not depend on `SKILL_REGISTRY`. No persistent data migration is required;
`mcp.json` is user-owned configuration and session archives are unchanged.
