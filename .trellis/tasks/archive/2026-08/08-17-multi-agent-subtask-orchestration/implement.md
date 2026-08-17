# Implementation plan: bounded Multi-Agent subtask orchestration

## Ordered checklist

1. Add focused policy/result types and validation in a new root module
   `orchestration.py`.
   - Define modes, task kinds, hard caps, request normalization, and stable
     aggregate/task status codes.
   - Keep the public request/policy/result records frozen and cover direct
     imports as part of the programmatic API contract.
   - Reject invalid or over-cap policy values before invoking a runner.
   - Explicitly validate `max_concurrency=1`, task kind, 256-character task ID,
     12,000-character task input, and unknown tool names.
   - Keep serialization deterministic, compact, and bounded.

2. Extend the leaf adapter in `subagent.py` without breaking the existing
   `run_subagent_task(...)->str` API.
   - Build aligned restricted schema/handler registries from an allowlist.
   - Keep write/edit/todo/subagent unavailable in every policy.
   - Use an isolated `ConversationContext`, task-kind system instruction, and
     structured leaf result.

3. Add the optional monotonic deadline path to `agent.agent_loop` and its
   execution state.
   - Preserve current behavior when no deadline is supplied.
   - Stop before starting another model/tool step after expiry.
   - Preserve one result per real tool-use ID and mark the enclosing task as
     timeout after an in-flight synchronous call returns late.
   - Record timeout in caller-owned bounded run-state metadata so late
     assistant text cannot be misclassified as success.

4. Implement `single`, ordered fan-out/join `parallel`, and fail-stop `chain`
   in `orchestration.py`.
   - Preserve input order.
   - Collect all parallel results and compute `success`/`partial`/`failure`.
   - Emit `chain_blocked` results with causes for unexecuted chain tasks.
   - Pass only the prior bounded successful output to the next chain task.

5. Extend the existing `subagent` tool in `tools.py`.
   - Keep `{task: string}` backward compatible.
   - Add strict optional multi-task fields and handler-level cross-field
     validation.
   - Do not expose policy escalation fields to the model.
   - Keep the delayed import and update schema/handler tests together.

6. Add focused standard-library tests.
   - New `tests/test_orchestration.py`: all modes, input order, aggregate
     statuses, task limit, hard-cap validation, safe/default tools, trusted
     bash opt-in, recursion rejection, output bounds, audit bounds, chain input
     transfer, and no persistence.
   - Assert `max_concurrency > 1`, overlong input, invalid kind, and unknown
     allowlist names fail before the runner/model is called.
   - Assert a nested programmatic orchestration call returns
     `recursion_limit` with zero second-level model requests.
   - Update `tests/test_subagent_context.py`: structured leaf execution,
     registry alignment, default isolation, and runtime recursive-tool denial.
   - Update `tests/test_agent.py`: deadline validation and fake-clock timeout
     behavior without real sleeps; preserve existing tool-batch semantics.
   - Update `tests/test_tools.py`: legacy/new schema shapes and bounded compact
     model-facing JSON.
   - In every fixture, restore `config.SYSTEM`, `config.client`,
     `skills.SKILL_REGISTRY`, `hooks.HOOKS`, `hooks._SETUP_COMPLETE`, and
     `state.CURRENT_TODOS` when touched; verify task-kind prompts never mutate
     process-wide `config.SYSTEM`.

7. Update executable contracts after implementation stabilizes.
   - `.trellis/spec/backend/directory-structure.md`
   - `.trellis/spec/backend/runtime-architecture.md`
   - `.trellis/spec/backend/context-management.md`
   - `.trellis/spec/backend/error-handling.md`
   - `.trellis/spec/backend/logging-guidelines.md`
   - `.trellis/spec/backend/quality-guidelines.md`

## Validation gates

Run from the repository root:

```powershell
python -m unittest discover -s tests -p "test_orchestration.py" -v
python -m unittest discover -s tests -p "test_subagent_context.py" -v
python -m unittest discover -s tests -p "test_agent.py" -v
python -m unittest discover -s tests -p "test_tools.py" -v
python -m unittest discover -s tests -p "test*.py" -v
python -m compileall agent.py subagent.py orchestration.py tools.py tests
git diff --check
```

Do not claim lint, formatting, type-check, coverage, or pytest success because
the repository does not configure those checks.

## Review gates

- Verify every model-visible tool schema has a same-name handler.
- Verify no leaf registry can contain `write_file`, `edit_file`, `todo_write`,
  or `subagent`, including trusted bash opt-in.
- Verify model input cannot raise numeric caps or enable bash.
- Verify recursive rejection occurs before a second-level model request.
- Verify parallel task failures do not stop sibling execution.
- Verify chain-blocked tasks never call the leaf runner.
- Verify aggregate truncation retains every task's ID/status/code/cause.
- Verify deadline tests use a fake clock and current main-agent calls are
  unchanged without a deadline.
- Verify task-kind system instructions and each touched process global are
  isolated/restored across tests.
- Verify no task prompt, model response, tool output, or audit body is added to
  `SessionStore` or persistent logs.

## Rollback points

- After step 2: the old string adapter must still pass before changing the
  public tool schema.
- After step 3: all pre-existing agent tests must pass with deadline omitted.
- After step 5: both legacy `{task}` and structured multi-task calls must pass
  before documentation updates.
- No storage migration is introduced, so rollback requires only code/spec/test
  reversion within this task's files.
