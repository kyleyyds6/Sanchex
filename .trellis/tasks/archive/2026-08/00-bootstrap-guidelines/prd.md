# Bootstrap Project Development Guidelines

## Goal

Replace the generic backend spec scaffold with source-backed guidance for the
Sanchex repository so future implementation and review agents follow the
project's actual runtime, extension, error, logging, and testing conventions.

## Background

- Sanchex is a single-repository, synchronous Python CLI with runtime modules
  at the repository root rather than under a package or `src/` directory.
- `main.py` owns terminal interaction, `agent.py` owns the reusable model/tool
  loop, and `tools.py`, `hooks.py`, `skills.py`, `subagent.py`, `config.py`, and
  `state.py` own the supporting runtime concerns.
- The only current test module is `tests/test_skills.py`, built with standard
  library `unittest` and explicit isolation of mutable global state.
- The repository has no database or ORM code and no configured formatter,
  linter, type checker, CI workflow, or pytest dependency.
- The existing `.trellis/spec/backend/` files are generic placeholders. The
  general guides under `.trellis/spec/guides/` are already populated.

Detailed evidence is recorded in
`.trellis/tasks/00-bootstrap-guidelines/research/repository-analysis.md`.

## Requirements

1. Reshape `.trellis/spec/backend/` around the real single-package runtime,
   including a dedicated runtime architecture and lifecycle guide.
2. Document module ownership, import boundaries, model/tool control flow,
   hook ordering, tool and skill registration contracts, and subagent limits.
3. Document the current error-as-string tool contract, hook blocking behavior,
   logging behavior, mutable-global-state constraints, and test isolation
   pattern with real source and test references.
4. Remove the database guideline because the repository has no database layer;
   do not replace it with speculative ORM or migration guidance.
5. Replace all placeholder prose with concise English guidance backed by real
   file paths, symbols, repeated patterns, and concrete anti-patterns.
6. Keep the backend index synchronized with the final file set and include
   practical pre-development and quality checklists.
7. Do not modify product source, dependencies, platform configuration, or the
   generic thinking guides as part of this task.

## Acceptance Criteria

- [x] `.trellis/spec/backend/index.md` links only to existing, project-specific
      backend spec files and accurately describes their scope.
- [x] The specs explain the full CLI-to-model-to-tool lifecycle and assign each
      root module a clear ownership boundary.
- [x] Extension rules cover both halves of tool registration, ordered hooks,
      skill discovery, and the non-recursive subagent tool set.
- [x] Error, logging, and quality guidance names real symbols and tests, records
      current limitations without presenting them as ideal behavior, and gives
      reliable verification commands.
- [x] `database-guidelines.md` is removed and no template placeholders, empty
      headings, or copied generic backend advice remain under `.trellis/spec/`.
- [x] The existing skill discovery tests pass with the documented repository
      test command.
- [x] No files outside `.trellis/spec/backend/` and this task directory are
      changed by the bootstrap work.

## Out Of Scope

- Refactoring the Python runtime or fixing the technical debt discovered during
  analysis.
- Adding database, API, package, async, lint, formatting, type-check, coverage,
  or CI infrastructure.
- Rewriting the general guides under `.trellis/spec/guides/`.
- Treating generic Trellis reviewer instructions as project conventions.

## Technical Notes

- Repository analysis used direct source inspection and independent read-only
  reviews. GitNexus and ABCoder are not exposed in this environment.
- The docs must distinguish existing contracts from known limitations. A
  limitation may become a review warning, but it must not be described as an
  already-adopted implementation pattern.
