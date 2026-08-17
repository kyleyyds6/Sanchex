# Directory Structure

## Repository Shape

The backend is a single-repository Python runtime whose canonical code lives in
the root-level `sanchex/` package. There is no `src/` install requirement,
route directory, service directory, ORM directory, or migration tree. Root
Python modules are compatibility aliases and must not regain implementation
ownership.

```text
.
├── main.py                    # legacy CLI entry
├── agent.py ... tools.py      # legacy module-identity aliases
├── sanchex/
│   ├── __main__.py
│   ├── app.py                 # composition root and interactive loop
│   ├── config.py
│   ├── agents/
│   │   ├── main/              # MainAgent plus independent main loop
│   │   └── subagent/          # Subagent plus independent leaf loop
│   ├── cli/                   # memory command and session helpers
│   ├── context/               # conversation facade, budget, safety
│   ├── memory/                # models, runtime, codec, projection, store
│   ├── mcp/                   # config, result normalization, runtime
│   ├── orchestration/         # models, policy, adapter, scheduler runtime
│   ├── tools/                 # definitions, implementations, registries
│   ├── hooks/
│   ├── sessions/
│   └── skills/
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
`sanchex.skills.catalog` reads one `SKILL.md` from each sorted immediate child directory;
skill roots are not Python packages and the workspace is never searched
recursively.

## Module Ownership

| Module | Responsibility and boundary |
| --- | --- |
| `sanchex/app.py` | Composition root, terminal loop, MCP/memory/session lifecycle, and final output. CLI parsing details live under `sanchex/cli/`. |
| `sanchex/agents/main/` | `MainAgent`, `MainTurn`, and the complete main synchronous model/tool loop. |
| `sanchex/agents/subagent/` | `Subagent`, `SubagentTask`, leaf policy/context isolation, and a complete loop that does not import the main loop or its run state. |
| `sanchex/orchestration/` | Immutable result models, bounded policy, model adapter/serialization, and deterministic `single`/`parallel`/`chain` scheduling. It owns no persistence. |
| `sanchex/context/` | Character-budgeted request copies, deterministic summaries, output bounds, and metadata-only file events behind `ConversationContext`. |
| `sanchex/sessions/store.py` | Versioned, bounded, atomic JSON persistence. Keep it cohesive as the session consistency boundary. |
| `sanchex/memory/` | Immutable models, runtime scope, safe codecs, projections, and `MemoryStore`. Event replay/mutation stays behind the store facade. |
| `sanchex/mcp/` | Pure config/result adapters plus `MCPRuntime`, which owns the SDK connection thread and shutdown sequence. |
| `sanchex/tools/` | Tool implementations, `ToolDefinition`, and separately declared main/subagent registries. |
| `sanchex/hooks/` | Lifecycle callback registry, setup guard, permission policy, console output, and stop summaries. |
| `sanchex/skills/` | Ordered multi-root Skill discovery, bounded indexing/search, and chunked loading. |
| Root `*.py` modules | Compatibility module aliases. They may forward entry or identity but must not contain a second implementation. |
| `tests/` | Standard-library `unittest` cases split by runtime area. |

## Import Direction

- Repository-controlled consumers, including `sanchex/` modules, ordinary
  tests, and documentation examples, import canonical `sanchex.*` names. Root
  module names are reserved for the forwarding shims and the dedicated
  compatibility assertions in `tests/test_package_structure.py`.
- Tests may import stable public values from a capability package facade, but a
  mock or monkeypatch must target the concrete canonical module where runtime
  code looks up the mutable collaborator.
- `sanchex.app` assembles runtime capabilities; reusable packages must not
  import the application or terminal loop.
- Main and subagent loops may share lower-level context/tool mechanics, but
  neither loop may import, call, inherit from, or reuse the other's loop or run
  state. Wire-level compatibility belongs in contract tests.
- `context`, `memory`, `mcp`, and `sessions` are lower-level capabilities. They
  must not import CLI or agent-loop modules.
- `MemoryStore`, `SessionStore`, and `MCPRuntime` remain deep facades over
  persistence or resource lifecycle. Do not expose intermediate mutable state
  merely to make their files smaller.
- `sanchex.tools.main_registry` explicitly declares all main tools.
  `subagent_registry` explicitly declares its smaller catalog and must not
  import or filter the main registry. MCP tools merge only into a main-run
  snapshot.
- The subtask path is main delegation handler -> orchestration runtime ->
  `Subagent.run` -> the independent subagent loop. Orchestration must not import
  `sanchex.app` or session persistence.
- `sanchex.skills.catalog` may update `config.SYSTEM` during setup, but skill
  discovery does not belong in the app or individual tool handlers.
- Put a new independent concern in its owning capability package. Avoid both a
  catch-all module and placeholder files with no meaningful responsibility.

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

Good local boundaries are `MainAgent.run(MainTurn)`,
`Subagent.run(SubagentTask)`, `orchestrate_subtasks`, `MemoryStore`, and
`MCPRuntime`. `ToolDefinition` keeps each schema and handler together, while
the two registry builders decide availability independently. Avoid putting
terminal prompts in either loop, parsing JSONL in the app/context package,
importing the app from a reusable module, sharing a loop through mode flags, or
adding a tool schema without its handler.
