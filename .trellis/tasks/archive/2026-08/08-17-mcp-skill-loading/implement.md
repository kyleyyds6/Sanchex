# MCP and Skill Loading Implementation Plan

## Preconditions

- [x] Confirm `prd.md` has no blocking open questions and the latest planning
      summary is approved by the user.
- [x] Activate the task with `task.py start` only after that approval.
- [x] Load `trellis-before-dev` and all referenced backend guidelines before
      editing runtime code.
- [x] Run the full baseline suite from the repository root (83 tests passed).

## 1. Configuration and Skill Index

- [x] Add pure path/config helpers in `config.py` for ordered skill roots and
      `<SANCHEX_HOME>/mcp.json`; preserve `SKILLS_DIR` compatibility.
- [x] Extend `skills.py` to scan ordered roots, de-duplicate resolved roots,
      isolate unreadable entries, retain first-wins identities, and return
      bounded diagnostics.
- [x] Bound the system-prompt catalog preview independently of total installed
      skills.
- [x] Add searchable/paged `list_skills` behavior and chunk-aware
      `load_skill(name, offset=0)` without breaking the one-argument call.
- [x] Register the main-agent `list_skills` schema/handler and extend the
      existing `load_skill` schema with optional offset. Keep restricted
      subagent allowlists unchanged and aligned.
- [x] Update setup-hook diagnostics without printing manifest bodies or secret
      values.

Validation checkpoint:

```powershell
python -m unittest discover -s tests -p "test_config.py" -v
python -m unittest discover -s tests -p "test_skills.py" -v
python -m unittest discover -s tests -p "test_tools.py" -v
python -m unittest discover -s tests -p "test_subagent_context.py" -v
```

## 2. MCP Configuration and Deep Runtime Module

- [x] Add `mcp>=2,<3` to `requirements.txt` and install it in the development
      environment before running MCP-focused tests.
- [x] Implement typed immutable MCP config records and strict JSON validation
      in new `mcp_runtime.py`, including transport inference, environment
      expansion, timeout caps, server/tool caps, and redacted diagnostics.
- [x] Implement the private production SDK connector for stdio and Streamable
      HTTP plus the injectable fake-connector seam used by tests.
- [x] Implement the private event-loop thread, bounded coroutine submission,
      persistent per-server session ownership, per-server call locks, and
      idempotent bounded shutdown.
- [x] Implement paginated tool discovery, schema validation/bounds, stable
      namespacing, collision rejection, copied registry publication, and
      synchronous handler closures.
- [x] Normalize MCP success/error/multimodal results into bounded strings
      without exposing binary bodies, config secrets, arguments, or raw
      exception text.

Validation checkpoint:

```powershell
python -m unittest discover -s tests -p "test_mcp_runtime.py" -v
```

## 3. Runtime Composition and Error Integration

- [x] Compose `MCPRuntime` in `main.run_cli()` after Setup and before the input
      loop; pass its merged snapshots to `agent_loop` and close it on every exit
      path without weakening final session saves.
- [x] Generalize `agent.py` timeout-text recognition so configurable MCP
      timeouts map to the existing structured `timeout` code while ordinary
      `Error:` results remain `tool_error`.
- [x] Make MCP `log_hook` previews metadata-only (public name plus argument
      keys), preserving permission-before-log order and hook return behavior.
- [x] Ensure no MCP schema/handler is inherited by default or trusted
      subagents.

Validation checkpoint:

```powershell
python -m unittest discover -s tests -p "test_agent.py" -v
python -m unittest discover -s tests -p "test_main_session.py" -v
python -m unittest discover -s tests -p "test_hooks.py" -v
python -m unittest discover -s tests -p "test_subagent_context.py" -v
```

## 4. Documentation and Local Secret Safety

- [x] Add `.sanchex/mcp.json` to `.gitignore`.
- [x] Document both transports, config inference, env placeholders,
      namespaced tool names, timeout fields, resilient startup, skill roots,
      `SANCHEX_SKILL_DIRS`, catalog paging, and restart-required discovery in
      `README.md` and `.env.example` where appropriate.
- [x] Include secret-free stdio and Streamable HTTP examples; do not commit a
      live local MCP configuration.

## 5. Focused Test Matrix

- [x] `tests/test_config.py`: default/additional roots, path separator parsing,
      relative/absolute resolution, root de-duplication, and MCP config path.
- [x] `tests/test_skills.py`: ordered multi-root discovery, absent roots,
      duplicates, unreadable/invalid manifests, bounded preview, search,
      pagination, chunk continuation, unknown-name bounds, and global cleanup.
- [x] `tests/test_tools.py`: `list_skills` and extended `load_skill` schemas match
      handlers; existing tools remain aligned.
- [x] `tests/test_mcp_runtime.py`: missing/invalid config, both transports,
      placeholder expansion/redaction, per-server failure isolation, paginated
      discovery, schema conversion, normalization collisions, caps, SDK error
      results, structured/text/multimodal success, timeout cancellation,
      registry alignment, idempotent close, and no live server/network use.
- [x] `tests/test_agent.py`: configurable timeout string maps to `timeout`, is
      retryable once, and retains existing 120-second bash behavior.
- [x] `tests/test_hooks.py`: MCP logging omits argument values/secrets.
- [x] `tests/test_main_session.py`: runtime setup/diagnostics/merged registries
      and shutdown coexist with session save on normal exit, EOF, interrupt,
      and setup degradation.
- [x] `tests/test_subagent_context.py`: strict/trusted registries still contain
      no MCP tools and preserve the documented allowlists.

Use fake clocks, fake async connectors, and synchronization primitives; never
sleep for real timeout durations or require a third-party MCP process.

## 6. Full Quality Gate

- [x] Run the authoritative suite (141 tests passed):

```powershell
python -m unittest discover -s tests -p "test*.py" -v
```

- [x] Run `trellis-check` for spec compliance, cross-layer data flow, registry
      alignment, dependency/import cycles, secret leakage, and missing tests.
- [x] Review the diff for unrelated refactors and generated/cache artifacts.
- [x] Perform the required Trellis code-spec update after implementation.
- [x] Commit the scoped implementation after user review.

## Risky Files and Rollback Points

- `mcp_runtime.py`: event-loop/thread ownership and SDK cleanup. Keep all SDK
  types behind this module and revert the module as one unit if lifecycle tests
  cannot prove bounded shutdown.
- `main.py`: preserve the outer session-save `finally`; verify every exit path
  before accepting composition changes.
- `agent.py`: change only timeout classification plus focused regression tests.
- `skills.py` / `config.SYSTEM`: restore global state in every test and retain
  the one-argument `load_skill` behavior.
- `tools.py` / `subagent.py`: compare schema and handler name sets after every
  registration change; never broaden restricted leaf capabilities implicitly.
