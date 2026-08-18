# Remove root compatibility modules

## Goal

Remove the obsolete repository-root Python compatibility layer so the
`sanchex/` package is the only supported Python import and CLI implementation
surface. This removes ambiguity about module ownership and prevents callers
from continuing to depend on legacy root-module names.

## Background

- Canonical implementation already lives under `sanchex/`.
- The 13 targeted root files only forward to canonical modules through
  `sys.modules` aliases or, for `main.py`, `sanchex.app.run_cli()`.
- Repository production code and ordinary tests already import `sanchex.*`.
- Current compatibility promises remain in `README.md`,
  `tests/test_package_structure.py`, and the backend Trellis specs, so those
  contracts must be removed or rewritten with the files.

## Requirements

- Delete exactly these tracked repository-root Python compatibility files:
  `agent.py`, `config.py`, `context.py`, `hooks.py`, `main.py`,
  `mcp_runtime.py`, `memory_store.py`, `orchestration.py`,
  `session_store.py`, `skills.py`, `state.py`, `subagent.py`, and `tools.py`.
- Keep the canonical `sanchex/` package and its `python -m sanchex` entry point
  unchanged.
- Update `README.md` so installation, invocation, and architecture guidance no
  longer advertise `python main.py` or root-module imports.
- Update `tests/test_package_structure.py` to remove tests and helper logic
  whose only purpose is enforcing the deleted compatibility layer, while
  preserving canonical entry-point, public ownership, and registry-boundary
  coverage.
- Update `.trellis/spec/backend/index.md`,
  `.trellis/spec/backend/directory-structure.md`, and
  `.trellis/spec/backend/runtime-architecture.md`, plus stale canonical paths
  in other current backend specs, so the documented contracts describe a
  package-only repository surface.
- Leave all other repository-root files and directories untouched, including
  `.env*`, Git/Trellis/editor metadata, `README.md`, `requirements.txt`,
  `docs/`, `tests/`, and local runtime/cache directories.

## Acceptance Criteria

- [x] None of the 13 listed compatibility files exists at the repository root.
- [x] `python -m sanchex` remains the documented and tested CLI entry point.
- [x] Repository-controlled source, tests, current README, and current backend
      specs no longer promise or exercise root-module compatibility or
      `python main.py`.
- [x] Canonical public-type ownership and independent subagent-registry tests
      remain covered by `tests/test_package_structure.py`.
- [x] `python -m unittest discover -s tests -p "test*.py" -v` passes.

## Out of Scope

- Moving or restructuring code inside `sanchex/`.
- Deleting non-Python root files, project directories, caches, virtual
  environments, or archived Trellis task history.
- Providing a deprecation period or replacement shims for external consumers
  that still import the removed root modules.

## Technical Notes

- This is a lightweight removal task; `design.md` and `implement.md` are not
  required.
- External callers using the legacy imports or `python main.py` will break by
  design. Canonical replacements are imports from `sanchex.*` and
  `python -m sanchex`.
