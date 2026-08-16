# Implementation Plan: Sanchex Trellis Specs

Implementation begins only after the user approves the latest planning summary.

## Ordered Checklist

- [x] Replace `directory-structure.md` with the actual root-module layout,
      ownership rules, import boundaries, naming conventions, and examples.
- [x] Add `runtime-architecture.md` for the shared agent loop, model/tool data
      flow, ordered hook lifecycle, dual tool registration, skill discovery,
      one-time setup, and non-recursive subagent contract.
- [x] Replace `error-handling.md` with the current error-string and blocking
      behavior, uncaught boundaries, safety constraints, and anti-patterns.
- [x] Replace `logging-guidelines.md` with the current console-hook behavior,
      attribution convention, sensitive-data limits, and change guidance.
- [x] Replace `quality-guidelines.md` with source-backed type/style rules,
      mutable-global-state test isolation, authoritative tests, and review gates.
- [x] Delete `database-guidelines.md` and update `backend/index.md` to match the
      final file set with pre-development and quality checklists.
- [x] Mark the bootstrap PRD checklist complete only after all verification
      commands pass.

## Validation

Run from the repository root:

```text
rg -n "To be filled|TODO: fill|placeholder|Replace with your actual|\(To be filled" .trellis/spec
python -m unittest discover -s tests -p "test*.py" -v
python ./.trellis/scripts/task.py validate 00-bootstrap-guidelines
git diff --check
git status --short
```

Also verify manually that every relative Markdown link in
`.trellis/spec/backend/index.md` resolves and that no generic guide is presented
as a repository-specific rule.

## Review Gates

- Check the final spec file list against `backend/index.md`.
- Check each important rule against the source anchors in
  `research/repository-analysis.md`.
- Confirm the diff contains no product source, dependency, platform config, or
  `.trellis/spec/guides/` changes.
- Re-run the full validation list after any correction.

## Risky Files And Rollback Points

- `backend/index.md` and the deletion of `database-guidelines.md` must land in
  the same change so navigation never points at a missing file.
- If a rule cannot be supported by current source or tests, remove or reword it
  as a limitation before proceeding.
- Documentation edits can be reverted independently; no runtime rollback is
  required.
