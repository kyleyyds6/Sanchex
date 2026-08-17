# Repository analysis: Multi-Agent subtask orchestration

## Scope

This note records the repository evidence used to plan the bounded Multi-Agent
orchestration task. It covers runtime entry points, subagent restrictions,
permission boundaries, execution budgets, context persistence, and tests.

## Runtime and tool flow

- `main.run_cli()` owns the terminal loop and invokes `agent_loop` with the
  global tool schemas, handlers, and the main session context
  (`main.py:97-125`). There is no separate command/API server.
- `agent.agent_loop(...)` is the reusable injected boundary for both main and
  delegated agents (`agent.py:620-658`). `_agent_loop` performs synchronous
  model requests and tool execution (`agent.py:661-732`).
- `_ExecutionState.execute_batch` executes tool blocks in order. The first
  failure makes later blocks `batch_aborted` without running their handlers or
  hooks (`agent.py:287-330`). This is a tool-batch contract, not a cross-task
  orchestration policy.
- Tool inputs are strict JSON objects. Undeclared fields are rejected, nested
  arrays/objects are validated, and handlers receive keyword arguments
  (`agent.py:155-224,415-430,468-470`).

## Existing subagent boundary

- `subagent.run_subagent_task` starts one isolated user message, reuses
  `agent_loop`, and returns the latest assistant text (`subagent.py:20-45`).
- `SUBAGENT_TOOLS` and `SUBAGENT_HANDLERS` exclude `subagent`, so current
  delegation is non-recursive (`subagent.py:13-17`). The project Codex config
  independently pins native agent depth to 1 (`.codex/config.toml:30-39`).
- The model-facing `subagent` tool currently accepts only `task: string` and is
  registered through both `TOOLS` and `TOOL_HANDLERS` (`tools.py:108-178`). Its
  delayed import avoids a module cycle.
- `tests/test_subagent_context.py:17-47` verifies default context isolation,
  explicit context forwarding, and recursive-tool exclusion.

## Permissions and global state

- `PreToolUse` runs `permission_hook` before logging. It applies a shell
  deny-list and asks about destructive or outside-workspace operations
  (`hooks.py:80-111,155-160`). Direct handler calls bypass this policy.
- Available tools are `bash`, `read_file`, `write_file`, `edit_file`, `glob`,
  `todo_write`, `load_skill`, and `subagent` (`tools.py:124-178`).
- `config.SYSTEM`, the Anthropic client, skill/hook registries, setup state, and
  todos are process-wide. The runtime has no async/thread/queue abstraction or
  per-agent concurrent isolation
  (`.trellis/spec/backend/runtime-architecture.md:25-27,128-137`).

## Existing budgets and persistence

- `DEFAULT_MAX_ITERATIONS = 20`; error messages are capped at 1,000 characters
  and audit string fields at 256 (`agent.py:17-19`).
- Shell execution uses a 120-second timeout (`tools.py:12-20`). Successful tool
  output is bounded at 12,000 characters (`context.py:12-17,159-186`).
- `SessionStore` persists only bounded summaries and metadata-only file events.
  It does not store full history, prompts, file bodies, edit text, or shell
  output (`session_store.py:12-20,140-215`; context-management spec).
- There is no durable subtask queue, orchestration checkpoint, or cross-process
  resume contract.

## Failure and test evidence

- Tool failures use structured JSON with stable codes, bounded messages,
  retryability, and optional causes (`agent.py:23-83`). Timeout mapping and
  retry behavior are covered by `tests/test_agent.py:371-421`.
- Permission rejection, handler exceptions, fail-fast tool batches, duplicate
  calls, loop limits, and audit bounds are covered in
  `tests/test_agent.py:233-298,348-369,423-562`.
- Context output bounds, tool-pair atomicity, summaries, redaction, and file
  metadata are covered by `tests/test_context.py` and `tests/test_tools.py`.
- Missing coverage before this task: orchestration modes, fan-out task limits,
  task-level timeout, chain failure blocking, aggregate output bounds, and
  runtime rejection of nested delegation.

## Planning implications

- Add orchestration as an independent root-module concern and reuse
  `agent_loop`; do not copy the model loop into a specialized agent.
- Preserve a backwards-compatible single-task tool shape while adding a
  structured multi-task request path.
- Build each leaf registry from an explicit allowlist and keep write tools,
  todo mutation, and recursive delegation unavailable.
- Keep MVP scheduling synchronous. Treat `parallel` as ordered fan-out/join,
  not as thread/async execution.
- Use separate in-memory contexts per leaf and return bounded structured
  results. Do not extend `SessionStore` for orchestration state.
