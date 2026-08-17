# Test and External Caller Migration Implementation Plan

## Preconditions

- [x] The user approves the final `prd.md`, `design.md`, and this plan in a
      message after the final planning summary.
- [x] Run `task.py start` only after that approval changes the task from
      `planning` to `in_progress`.
- [x] Load `trellis-before-dev` before editing product or test files and reread
      the task artifacts plus relevant backend specs.
- [x] Record `git status` and preserve any user changes that appear after this
      plan was written.
- [x] Run the full baseline from the repository root:
      `python -m unittest discover -s tests -p "test*.py" -v`.

## Stage 1: Migrate Foundation And Contract Tests

- [x] Read each target test completely before editing it.
- [x] Migrate canonical imports in:
      `test_config.py`, `test_context.py`, `test_hooks.py`,
      `test_agent_contracts.py`, and `test_agent_interfaces.py`.
- [x] Import public context values from `sanchex.context`; import markers,
      private grouping helpers, budget constants, and mutable globals from their
      concrete owner modules.
- [x] Preserve existing setup/teardown, assertions, patch aliases, and test
      method names.
- [x] Run each target with the repository's discovery layout:
      `python -m unittest discover -s tests -p "<target-file>.py" -v`.

Rollback point: restore only these five import blocks if a patch no longer
reaches its owner; do not compensate by changing runtime code.

## Stage 2: Migrate Capability Store And Catalog Tests

- [x] Read each target test completely before editing it.
- [x] Migrate canonical imports in:
      `test_memory_store.py`, `test_session_store.py`,
      `test_mcp_runtime.py`, and `test_skills.py`.
- [x] Keep concrete module aliases for tests that patch `os.replace`, constants,
      MCP adapters, skill roots, or registries; use capability exports for
      stable public records and facades.
- [x] Verify global-state restoration is unchanged.
- [x] Run each target with the repository's discovery layout:
      `python -m unittest discover -s tests -p "<target-file>.py" -v`.

Rollback point: restore the affected file's import block when a canonical owner
is wrong; persisted fixtures and runtime modules must remain untouched.

## Stage 3: Migrate Composition And Interaction Tests

- [x] Read each target test completely before editing it.
- [x] Migrate canonical imports in:
      `test_agent.py`, `test_main_session.py`, `test_subagent_context.py`,
      `test_tools.py`, and `test_orchestration.py`.
- [x] Preserve local aliases such as `agent`, `main`, `subagent`, `tools`, and
      `orchestration` so existing patch statements remain narrow.
- [x] For every `patch.object`, confirm the imported module is the one where the
      called implementation resolves that attribute.
- [x] Keep legacy session fallback and legacy subagent request-shape assertions
      unchanged.
- [x] Run each target with the repository's discovery layout:
      `python -m unittest discover -s tests -p "<target-file>.py" -v`.

Rollback point: revert one test module at a time if its patch behavior changes;
the compatibility aliases remain available during diagnosis.

## Stage 4: Add The Import Architecture Guard

- [x] Read `tests/test_package_structure.py` and the existing AST architecture
      test in `tests/test_agent_interfaces.py` immediately before editing.
- [x] Move the 13 legacy alias mappings to one module-level constant and keep the
      current identity test driven from that mapping.
- [x] Add an independent exact-key assertion for all 13 legacy module names so
      the shared mapping cannot shrink without a compatibility failure.
- [x] Add an AST-based test that scans canonical production sources and ordinary
      business tests for absolute legacy imports and literal dynamic imports.
- [x] Factor the AST inspection into a test-local helper and cover direct
      imports, `importlib.import_module("agent")`, `__import__("tools")`,
      canonical imports, stable line numbers, and stable violation formatting
      with synthetic source.
- [x] Exclude only the dedicated compatibility test file and report every
      violation as `relative/path.py:line: module` in stable order.
- [x] Keep both entry-point dispatch tests and public ownership assertions.
- [x] Run `test_package_structure.py` and `test_agent_interfaces.py` separately
      with `python -m unittest discover -s tests -p "<target-file>.py" -v`.

Rollback point: remove only the new guard or narrow a proven false-positive;
do not add broad allowlists for unresolved violations.

## Stage 5: Update Invocation Documentation

- [x] Make `python -m sanchex` the primary README launch command.
- [x] Document `python main.py` immediately afterward as a retained compatibility
      command that reaches the same application.
- [x] Preserve the canonical-package and new-code import guidance.
- [x] Search tracked documentation and configuration for other legacy Sanchex
      commands or imports; classify any new hit before editing it.

Rollback point: README wording can be reverted independently; no runtime entry
point changes are part of this stage.

## Stage 6: Full Verification

- [x] Search for direct legacy imports outside the dedicated compatibility test:
      `rg -n "^(from|import) (agent|config|context|hooks|main|mcp_runtime|memory_store|orchestration|session_store|skills|state|subagent|tools)\\b" tests sanchex -g "!test_package_structure.py"`.
- [x] Confirm all root shims still contain only module-identity forwarding and
      no implementation changes.
- [x] Run the focused package structure test:
      `python -m unittest discover -s tests -p "test_package_structure.py" -v`.
- [x] Run the authoritative full suite:
      `python -m unittest discover -s tests -p "test*.py" -v`.
- [x] Run `git diff --check` and inspect the full diff for scope, patch-target
      drift, accidental assertion changes, and unrelated production edits.
- [x] Run `trellis-check` for spec, reuse, test, and cross-file consistency.
- [x] Do not claim lint, format, type-check, coverage, packaging, pytest, live
      MCP, or live model verification.

## Completion Review

- [x] All 14 business test files use canonical imports.
- [x] The AST guard protects canonical production code and ordinary business
      tests from legacy-root import regressions.
- [x] All 13 legacy aliases and both CLI dispatch paths remain covered.
- [x] README makes the canonical command primary and labels the compatibility
      command accurately.
- [x] Legacy session and request-shape behavior remains tested.
- [x] Full tests pass and the diff contains no runtime behavior change.

## Verification Outcome

- Focused package-structure suite: 8 tests passed.
- Authoritative full suite: 160 tests passed.
- Repository search found no forbidden legacy imports outside the dedicated
  compatibility test.
- Root compatibility shims and all production files are unchanged.
- Independent reviews found no code, patch-owner, scope, or spec-compliance
  defects.
- No `.trellis/spec/` update is needed because this task enforces existing
  canonical-import and compatibility contracts without changing them.
