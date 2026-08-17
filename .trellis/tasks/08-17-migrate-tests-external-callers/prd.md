# Migrate tests and external callers

## Goal

Complete the consumer-side migration after the canonical `sanchex/` runtime
package was introduced, so the repository verifies and documents the canonical
architecture without breaking existing callers. Repository-controlled tests and
user-facing invocation guidance should use canonical capability modules and the
canonical package entry point, while intentional legacy compatibility remains
isolated and observable.

## Background

- The canonical implementation lives under `sanchex/`; root Python modules are
  module-identity compatibility aliases and must not regain implementation
  ownership (`.trellis/spec/backend/directory-structure.md:5-8,59-61`).
- The preceding structure-refactor task intentionally retained root aliases and
  both CLI entry points, and deferred consumer migration
  (`.trellis/tasks/archive/2026-08/08-17-refactor-project-structure/design.md:236,315,337`).
- Repository inspection found 35 legacy-root import statements across 14
  business test files. Canonical imports already coexist with legacy imports in
  the agent interface and contract tests.
- `tests/test_package_structure.py:19-40` deliberately verifies all 13 legacy
  module names resolve to the same module objects as their canonical targets;
  `tests/test_package_structure.py:42-52` deliberately verifies both CLI
  launchers dispatch to `sanchex.app.run_cli`.
- Production code under `sanchex/` already uses canonical relative imports;
  no production import of a legacy root module was found.
- The only repository-controlled non-test caller found is the README launch
  example: `README.md:10` uses `python main.py`, while `README.md:12` already
  lists `python -m sanchex` as an equivalent entry point. `README.md:17-19`
  directs new code to capability packages and describes root modules as
  compatibility aliases.
- The repository is source-tree based: it has no `pyproject.toml`, `setup.py`,
  `setup.cfg`, or console-script metadata. This task cannot assume an installed
  distribution entry point.

## In Scope

- Canonical import migration in `test_agent.py`, `test_agent_contracts.py`,
  `test_agent_interfaces.py`, `test_config.py`, `test_context.py`,
  `test_hooks.py`, `test_main_session.py`, `test_memory_store.py`,
  `test_mcp_runtime.py`, `test_orchestration.py`, `test_session_store.py`,
  `test_skills.py`, `test_subagent_context.py`, and `test_tools.py`.
- Focused legacy-import regression coverage in
  `tests/test_package_structure.py`.
- Canonical and compatibility invocation guidance in `README.md`.

## Requirements

- R1. Replace legacy root-module imports in repository-controlled business
  tests with the owning canonical modules under `sanchex/`.
- R2. Preserve each test's behavior and patching semantics. Patches of mutable
  globals, clocks, handlers, or composition-root collaborators must target the
  canonical module where the implementation performs the lookup.
- R3. Keep legacy module identity, root-script dispatch, legacy session storage,
  legacy subagent request shapes, and other intentional compatibility behavior
  covered by narrowly scoped compatibility tests.
- R4. Make `python -m sanchex` the primary README invocation and retain
  `python main.py` as a documented compatibility command.
- R5. Add a regression guard that fails when production code or ordinary
  business tests introduce new dependencies on legacy root module names,
  excluding the explicit compatibility test matrix.
- R6. Do not change runtime behavior, persisted data, wire formats, public tool
  names, or agent lifecycle semantics as part of the import migration.
- R7. Keep the authoritative validation command unchanged:
  `python -m unittest discover -s tests -p "test*.py" -v`.

## Acceptance Criteria

- [x] AC1. The 14 identified business test files use canonical `sanchex.*`
      imports; a repository search finds no legacy root import outside explicit
      compatibility tests.
- [x] AC2. `tests/test_package_structure.py` independently asserts the exact
      13-name legacy key set, verifies every legacy-to-canonical module-identity
      mapping, and verifies the supported CLI entry points.
- [x] AC3. Tests that patch `config`, hooks, agent clocks, app collaborators,
      MCP internals, stores, skills, tools, or orchestration continue to patch
      the module that owns the runtime lookup and retain their original
      assertions.
- [x] AC4. The README presents `python -m sanchex` as the canonical launch
      command and accurately describes any retained compatibility command.
- [x] AC5. A focused architecture test prevents accidental legacy-root imports
      in canonical production code and ordinary business tests without blocking
      intentional compatibility coverage.
- [x] AC6. Legacy session fallback and legacy subagent request compatibility
      tests remain behaviorally unchanged.
- [x] AC7. The full standard-library test suite passes from the repository root.
- [x] AC8. No lint, formatter, type-check, coverage, packaging, or pytest claim
      is made because the repository does not configure those checks.

## Out of Scope

- Changes to runtime behavior or public model/tool/session/memory contracts.
- Packaging the project or adding a console-script entry point.
- Moving the test directory hierarchy; current project guidance keeps
  `tests/test_<area>.py`.
- Deleting or deprecating the 13 root compatibility aliases or the root
  `main.py` script.
- Unrelated production cleanup, including the currently unused
  `_legacy_session_store` import in `sanchex/app.py`.
- Migrating third-party code outside this repository; such callers are not
  discoverable or editable from the current workspace.

## Key Decisions

- KD1. "External callers" means repository-controlled consumers and invocation
  guidance. Migrate them to canonical APIs while retaining all 13 root import
  aliases and `python main.py` as supported compatibility.
- KD2. Third-party callers outside this repository are not directly migratable;
  the retained aliases and compatibility command prevent this task from
  breaking them.
