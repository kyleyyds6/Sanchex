# Test and External Caller Migration Design

## 1. Design Summary

This is a consumer migration, not a compatibility removal. Ordinary repository
tests will import canonical `sanchex` capability modules directly, and the
README will present `python -m sanchex` as the primary command. All 13 root
module-identity aliases and the root `main.py` launcher remain supported and
continue to be verified by dedicated compatibility tests.

The implementation should be import-only for existing business tests: preserve
test bodies, assertions, fixtures, and local alias names wherever possible. A
test that currently patches `agent.time.monotonic`, for example, should import
`sanchex.agents.main.loop as agent` so the patch still reaches the module where
the runtime performs the lookup.

No production module under `sanchex/`, root compatibility shim, persisted data
format, or runtime contract changes in this task.

## 2. Scope And Ownership

In-scope files are:

- 14 business test modules that still contain legacy root imports;
- `tests/test_package_structure.py` for a static import regression guard;
- `README.md` for canonical invocation guidance.

The root compatibility modules and all production modules are verification
targets only. The unused canonical `_legacy_session_store` import observed in
`sanchex/app.py` is unrelated cleanup and is explicitly deferred.

## 3. Canonical Import Mapping

Tests should use stable package exports for public values and concrete owner
modules when they patch globals or exercise private implementation helpers.

| Legacy local module | Canonical source |
| --- | --- |
| `agent` | `from sanchex.agents.main import loop as agent` |
| `config` | `from sanchex import config` |
| `context` public values | `from sanchex.context import ...` |
| `context` markers/private helpers | `sanchex.context.conversation` |
| context budget constants | `sanchex.context.budget` |
| `hooks` | `from sanchex.hooks import runtime as hooks` |
| `main` | `from sanchex import app as main` |
| `mcp_runtime` | `from sanchex.mcp import runtime as mcp_runtime` |
| `memory_store` | `from sanchex.memory import store as memory_store` |
| memory public values | `from sanchex.memory import ...` |
| `orchestration` | `from sanchex.orchestration import runtime as orchestration` |
| `session_store` | `from sanchex.sessions import store as session_store` |
| session public values | `from sanchex.sessions import ...` |
| `skills` | `from sanchex.skills import catalog as skills` |
| `subagent` | `from sanchex.agents.subagent import runtime as subagent` |
| `tools` | `from sanchex.tools import registry as tools` |

Keeping familiar local aliases avoids broad test-body renames while removing
the dependency on root compatibility imports. It also makes each patch target
visibly canonical at the import boundary.

## 4. Migration Groups

### 4.1 Foundation And Contracts

Migrate `test_config.py`, `test_context.py`, `test_hooks.py`,
`test_agent_contracts.py`, and `test_agent_interfaces.py`. These establish the
shared mutable configuration, hook lifecycle, context ownership, and independent
loop contracts used by later tests.

### 4.2 Capability Stores And Catalogs

Migrate `test_memory_store.py`, `test_session_store.py`,
`test_mcp_runtime.py`, and `test_skills.py`. Module aliases remain necessary
where tests patch constants, `os.replace`, SDK adapters, or catalog globals;
public records and facades should come from capability package exports.

### 4.3 Composition And Cross-Capability Tests

Migrate `test_agent.py`, `test_main_session.py`,
`test_subagent_context.py`, `test_tools.py`, and `test_orchestration.py` last.
These files have the highest patching risk because they replace app
collaborators, clocks, agent-loop adapters, orchestration executors, and tool
registry dependencies.

Each group receives focused tests before the next group. The compatibility
aliases provide a narrow rollback path if one canonical patch target proves
incorrect.

## 5. Static Regression Guard

Extend `tests/test_package_structure.py`, where package ownership and legacy
alias behavior are already verified.

- Promote the 13-name legacy-to-canonical mapping to one module-level constant
  shared by the existing identity test and the new guard.
- Assert its exact legacy key set independently, so deleting or replacing a
  mapping entry cannot silently weaken both the identity test and the guard.
- Parse Python sources with the standard-library `ast` module, following the
  existing architecture-test pattern in `tests/test_agent_interfaces.py`.
- Scan every `sanchex/**/*.py` file and every ordinary `tests/test_*.py` file.
- Exclude `tests/test_package_structure.py` itself because it owns explicit
  compatibility coverage. Root shims are outside the scanned `sanchex/` tree.
- Reject absolute `ast.Import` and `ast.ImportFrom` nodes whose first module
  component is a legacy name.
- Also reject literal-string calls to `importlib.import_module` or `__import__`
  for a legacy name; non-literal dynamic imports are not statically decidable.
- Report stable repository-relative paths and line numbers for every violation
  in one assertion so batch regressions are actionable.
- Keep the AST inspection in a module-local test helper and exercise it with
  synthetic source containing direct imports, both supported literal dynamic
  import forms, and canonical non-violations. This locks the branches and the
  `path:line:module` report independently of the current repository contents.

This guard and its helper remain local to the architecture test. They do not
create a production utility or public API.

## 6. README Contract

The setup block will launch with `python -m sanchex`. A nearby compatibility
note will retain `python main.py` and state that it dispatches to the same
application entry point. The existing statement that new Python code should
import capability packages remains.

This is documentation of the selected compatibility policy, not a new packaging
contract. No console script or install metadata is introduced.

## 7. Compatibility And Behavioral Invariants

- `import <legacy>` remains the same module object as its canonical target for
  all 13 aliases.
- `python main.py` and `python -m sanchex` both dispatch once to
  `sanchex.app.run_cli`.
- Tests for legacy session fallback and legacy subagent request shapes retain
  their existing assertions; only their implementation imports change.
- Mutable global state continues to be restored by current fixtures.
- No test starts using live model, MCP server, or real timeout dependencies.
- Test discovery remains `tests/test_<area>.py` under standard-library
  `unittest`.

## 8. Risks And Mitigations

### Patch Target Drift

A syntactically correct canonical import can patch the wrong owner module.
Preserve module aliases for patch-heavy tests, inspect the runtime lookup, and
run each affected file immediately after migration.

### Public Export Versus Owner Module

Capability `__init__.py` files intentionally expose only stable public values.
Private helpers, markers, constants, and patchable globals must come from their
concrete owner modules instead of expanding package exports for test
convenience.

### Compatibility Coverage Accidentally Removed

The new static guard excludes only the dedicated compatibility test file. The
identity matrix and both launcher tests remain mandatory and are run separately
before the full suite.

### Import-Time Shared State

Canonical imports resolve to the same module objects as the aliases today, but
tests must still restore `config`, hooks, skills, tools, and other module state.
This task does not broaden or redesign fixture isolation.

## 9. Rollback

Changes are grouped by test capability. If a focused group fails, revert only
that group's import changes and identify the actual lookup owner before
continuing. README and the AST guard are applied after all consumer imports are
green, so they can be rolled back independently without touching runtime code.

## 10. Alternatives Rejected

- Remove root shims now: rejected by the approved compatibility boundary and
  the preceding architecture contract.
- Import everything from `sanchex`: rejected because the package root is not a
  broad facade and capability packages intentionally have narrow exports.
- Use regex for the regression guard: rejected because Python AST distinguishes
  imports from comments and ordinary strings and supplies precise line numbers.
- Rename every local module reference in test bodies: rejected as unnecessary
  churn; canonical imports can retain clear local aliases.
- Move tests into `unit/` and `integration/`: rejected because current project
  guidance explicitly keeps `tests/test_<area>.py`.
