# ReAct Execution Loop Implementation Plan

## Checklist

- [x] 1. Add the structured permission blocker in `hooks.py`; preserve hook registration order, legacy string blockers, setup behavior, and bounded console output.
- [x] 2. Extend the `agent_loop` interface with validated `max_iterations` and optional `audit_log`, passing both into the private implementation.
- [x] 3. Add private failure encoding, audit construction, schema validation, argument canonicalization, and duplicate-state helpers in `agent.py`.
- [x] 4. Refactor `_agent_loop` into the explicit ReAct stage order, including Pre/Post hook exception isolation, legacy `Error:` adaptation, and one result per tool-use ID.
- [x] 5. Implement fail-fast batch behavior so the first failure prevents all remaining handlers and emits linked `batch_aborted` results and audit records.
- [x] 6. Implement model-request budgeting and a valid `loop_limit` terminal text event without fabricating a tool-use ID.
- [x] 7. Add shared `latest_response_text` extraction, then update the testable `main.py` print adapter and `subagent.py` text adapter to surface `loop_limit` while preserving normal assistant text and restricted tools.
- [x] 8. Add `tests/test_agent.py` fakes and focused cases for successful flow, schema/handler precedence, permission decisions, HookBlock defaults and explicit retryability, Post-hook return/exception behavior, message truncation, legacy errors, fail-fast batches, duplicates/retry, iteration limits including invalid booleans, audit redaction/zero sizes, malformed/dictionary blocks, and caller adapters.
- [x] 9. Run the complete test suite and inspect the full diff against the PRD, design, backend specs, and dual registry/subagent invariants.

## Validation

Run from the repository root:

```text
python -m unittest discover -s tests -p "test*.py" -v
```

No lint, formatter, type checker, coverage, pytest, or CI command is configured; do not claim those checks.

Focused manual inspections:

```text
git diff -- agent.py hooks.py main.py subagent.py tests/test_agent.py
python ./.trellis/scripts/task.py validate 08-16-react-execution-loop
```

## Review Gates

- Every assistant tool-use ID has exactly one user tool-result, including the fail-fast remainder.
- No handler, Pre hook, or Post hook runs for `batch_aborted` calls.
- Success content remains raw text; every failure tool result has `is_error=True` and parseable JSON content.
- Duplicate state is per loop invocation and allows only one identical retry after a retryable result.
- `messages.create` never exceeds `max_iterations`, and `loop_limit` never fabricates a tool-use ID.
- Invalid iteration budgets, including booleans, fail before setup or a model request.
- Audit records contain no arguments, prompts, raw exception messages, or output bodies.
- Pre-execution and aborted audit records use `output_size=0`; error messages truncate deterministically at 1000 characters.
- Unknown schema and missing handler remain distinct, and a normal non-`None` Post-hook return preserves existing ignored behavior.
- Permission hook order and subagent recursion restriction remain intact.
- Tests restore all touched module globals.

## Risky Files And Rollback Points

- `agent.py`: highest-risk message and execution contract. Keep changes behind the existing `agent_loop` interface and validate after each lifecycle step.
- `hooks.py`: permission classification and hook ordering. Re-run denial/rejection tests after edits.
- `main.py` and `subagent.py`: only terminal-event extraction should change; normal text behavior is a rollback checkpoint.
- `tests/test_agent.py`: fake responses must use the same attribute access shape as the runtime without depending on private SDK constructors.

If a checkpoint fails, revert only the current implementation chunk before proceeding; there is no data migration to reverse.
