# Directory Structure

## Repository Shape

The backend is a flat, single-repository Python runtime. There is no `src/`
package, route directory, service directory, ORM directory, or migration tree.
Keep the existing root-module shape unless a separate task deliberately plans a
package migration.

```text
.
├── agent.py
├── config.py
├── context.py
├── hooks.py
├── main.py
├── memory_store.py
├── mcp_runtime.py
├── orchestration.py
├── session_store.py
├── skills.py
├── state.py
├── subagent.py
├── tools.py
├── .env.example
├── requirements.txt
├── tests/
│   └── test_<area>.py
├── .sanchex/
│   ├── mcp.json             # optional local, gitignored MCP configuration
│   └── runtime/             # local, gitignored Sanchex runtime state
│       ├── sessions/        # per-session summary and file metadata
│       └── memory/          # shared events.jsonl plus generated memory.md
└── .trellis/
    ├── spec/
    ├── tasks/
    └── workspace/
```

`config.skill_roots()` returns the optional `<WORKDIR>/skills`,
`<WORKDIR>/.agents/skills`, and `SANCHEX_SKILL_DIRS` roots in precedence order.
`skills.py` reads one `SKILL.md` from each sorted immediate child directory;
skill roots are not Python packages and the workspace is never searched
recursively.

## Module Ownership

| Module | Responsibility and boundary |
| --- | --- |
| `main.py` | Terminal setup, input loop, user history, and final text printing. It is the CLI entry point, not a reusable service layer. |
| `agent.py` | Reusable synchronous Anthropic conversation/tool loop. It receives tool schemas and handlers by injection. |
| `orchestration.py` | Bounded subtask request validation, `single`/`parallel`/`chain` scheduling, recursion state, aggregation, and model-facing JSON serialization. It does not own a model loop or persistence. |
| `context.py` | Character-budgeted request copies, deterministic summaries, output bounds, and metadata-only file events. It does not own the loop or CLI. |
| `session_store.py` | Versioned, bounded, atomic JSON persistence for session summary and file-event state. |
| `memory_store.py` | Structured cross-session memory events, reducer, review transitions, deterministic retrieval, Markdown projection, and process-local runtime scope. |
| `mcp_runtime.py` | Strict local MCP configuration, official SDK transport/session ownership, bounded discovery and invocation, namespaced main-agent registry snapshots, result normalization, and shutdown. Async SDK details do not escape its synchronous handler interface. |
| `tools.py` | Tool implementations, Anthropic schemas, and the `TOOL_HANDLERS` registry. Keep tool-specific filesystem, shell, todo, skill, and subagent adapters here while this flat layout remains. |
| `hooks.py` | Lifecycle callback registry, setup guard, permission policy, console hook output, and stop/output summaries. |
| `skills.py` | Ordered multi-root `SKILL.md` discovery, isolated parsing, bounded metadata indexing/system-prompt preview, paged search, and chunked on-demand loading. |
| `subagent.py` | One restricted leaf-agent execution, allowlisted schema/handler construction, structured leaf results, and the legacy text adapter. It reuses `agent_loop`; it does not own a second loop. |
| `config.py` | Import-time environment loading, working directory, configurable Sanchex home, Anthropic client, model ID, and mutable system prompt. |
| `state.py` | The process-wide `CURRENT_TODOS` list used by the todo tool. |
| `tests/` | Standard-library `unittest` cases split by runtime area. |

## Import Direction

- `main.py` may assemble the runtime by importing `agent`, `hooks`, and
  `tools`; reusable modules must not import the CLI entry point.
- `agent.py` owns the loop and uses hook/config interfaces. It should not take
  terminal input or discover files directly.
- `context.py` and `session_store.py` are lower-level helpers. The CLI assembles
  them; neither module imports `main.py`, and `context.py` does not import
  `agent.py` or `tools.py`.
- `memory_store.py` may reuse `context.redact_sensitive_text`, but it imports
  neither the CLI, model loop, tools, nor subagent modules. `main.py` assembles
  it, `tools.py` uses only its runtime accessor, and `context.py` never parses
  memory events.
- `main.py` composes `mcp_runtime.MCPRuntime` with the built-in schemas and
  handlers. `mcp_runtime.py` may import lower-level output bounds from
  `context.py`, but it must not import `main.py`, `agent.py`, or the restricted
  subagent registries.
- The subtask path is `tools.run_subagent` (lazy import) -> `orchestration` ->
  `subagent` -> `agent`. `subagent.py` imports the completed registries from
  `tools.py`, so `tools.py` must not import either orchestration module at
  module-load time. `orchestration.py` must not import `main.py`.
- `skills.py` may update `config.SYSTEM` during setup, but skill discovery does
  not belong in `main.py` or in an individual tool handler.
- Put a new independent concern in its own root module rather than silently
  growing a catch-all registry or lifecycle module. If a change crosses these
  boundaries, document the import direction in its task design.

## Naming And Placement

- Use `snake_case` for module, function, and local names, and type annotations
  in the existing Python 3.10+ style (`list[...]`, `dict[...]`, `str | None`).
- Use uppercase names for module-level registries and constants such as
  `TOOLS`, `TOOL_HANDLERS`, `HOOKS`, and `CURRENT_TODOS`.
- Keep tests in `tests/test_<area>.py`, use `TestCase` classes when shared setup
  is needed, and name methods `test_<behavior>` as in `test_skills.py`.
- Keep Trellis documentation under `.trellis/`; do not place agent workflow
  prose in runtime modules.

## Examples And Anti-Patterns

Good local boundaries are `agent.agent_loop` (injected dependencies),
`orchestration.orchestrate_subtasks` (policy and scheduling),
`subagent.execute_subagent_task` (one leaf over the shared loop), and
`skills.setup_skills` (one setup operation for skill discovery), and
`memory_store.MemoryStore` (one event-store owner). Avoid putting terminal
prompts in `agent.py`, parsing JSONL in `main.py` or `context.py`, importing
`main.py` from a reusable module, or adding an entry to only one of the two
tool registries.
