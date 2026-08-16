# Quality Guidelines

## Baseline

The project uses Python 3.10+ syntax and standard-library `unittest`. Existing
modules use short docstrings, `snake_case` names, type annotations such as
`list[...]` and `str | None`, and imports grouped as standard library, blank
line, third-party/local modules. There is no repository formatter, linter, type
checker, coverage tool, pytest dependency, or CI configuration.

Do not report an unconfigured tool as passing. The authoritative local test
command is:

```text
python -m unittest discover -s tests -p "test*.py" -v
```

Run it from the repository root with the root available on `PYTHONPATH`.

## Required Runtime Contracts

- Keep `agent.agent_loop` dependency-injected: tool schemas and handlers are
  arguments, not hidden imports or terminal concerns.
- Add or rename a tool in both `tools.TOOLS` and `tools.TOOL_HANDLERS`; review
  the exact name and required schema fields together.
- Preserve hook order and the first non-`None` blocking result in
  `hooks.trigger_hooks`.
- Keep `subagent.SUBAGENT_TOOLS` and `SUBAGENT_HANDLERS` free of `subagent` so
  delegated work cannot recursively delegate.
- Treat `config.SYSTEM`, `skills.SKILL_REGISTRY`, `hooks.HOOKS`,
  `hooks._SETUP_COMPLETE`, and `state.CURRENT_TODOS` as shared mutable state,
  not local fixtures or thread-safe stores.

## Tests And Isolation

Follow the existing `tests/test_<area>.py` modules as the current test style:

- use `unittest.TestCase` and `test_<behavior>` names;
- use `tempfile.TemporaryDirectory()` for filesystem fixtures;
- save and restore module globals in `setUp`/`tearDown` or a `finally` block;
- use exact assertions for user/model-facing strings and registry contents;
- restore temporary `skills.SKILLS_DIR` values even when setup fails.

The existing isolation pattern saves the shared prompt and clears the registry
on both sides of each test:

```python
def setUp(self):
    self.original_system = config.SYSTEM
    skills.SKILL_REGISTRY.clear()

def tearDown(self):
    config.SYSTEM = self.original_system
    skills.SKILL_REGISTRY.clear()
```

The existing tests cover skills, the ReAct loop, context budgeting, session
storage, bounded tool outputs, and CLI session helpers. Changes in `hooks.py` or
`subagent.py`, and new behavior in any covered module, should still add focused
`unittest` cases rather than relying only on adjacent integration tests.

## Review-Sensitive Limitations

The following are known properties of the current code and must be considered
before extending it:

- configuration, client creation, skill setup, hooks, and todos have import- or
  process-wide side effects;
- tool and hook exceptions do not share one error boundary;
- message blocks are consumed through runtime attributes rather than explicit
  project-defined response types;
- shell and path safety is primarily enforced by `PreToolUse`, not by every
  handler;
- the runtime is synchronous, with no concurrency or async abstraction.

Do not hide these limitations with a broad refactor during an unrelated task.
If a change relies on one of them, state the dependency in its design and test
the affected global state or hook path explicitly.

## Forbidden Change Patterns

- A tool schema without a matching callable, or a callable that is not exposed
  through the schema list.
- A test that leaves a global registry, prompt, skill directory, or todo list
  modified for later tests.
- A new callback that returns a truthy value accidentally and blocks a tool.
- A new subagent path that restores recursive delegation.
- A new validation command or dependency described as project policy when it is
  not present in repository configuration.

## Review Checklist

- Is the new behavior in the module that owns the corresponding boundary?
- Are imports still acyclic, including the delayed `subagent` import?
- Are schemas, handlers, hook registration, and return shapes synchronized?
- Are permission and logging effects ordered and bounded?
- Are global state and import-time environment effects isolated in tests?
- Are current error strings and synchronous assumptions preserved or explicitly
  migrated?
- Does the focused test suite pass, and does the final diff stay within scope?

## ReAct Regression Checklist

When changing `agent_loop`, add fake-client `unittest` coverage for the full
stage order and these invariants:

- validate `max_iterations` (including `bool`) before setup/model calls;
- return parseable `is_error=True` JSON for every tool failure; when context is
  disabled, keep handler success content raw, and when it is enabled, apply the
  documented success-output bound without changing the failure envelope;
- abort all later blocks in a failed response without invoking their validation,
  hooks, or handlers;
- reject repeated IDs and permit at most one retry for an explicitly retryable
  semantic fingerprint;
- keep audit entries metadata-only and restore every modified module global;
- verify both SDK attribute blocks and request dictionary blocks, plus main and
  restricted-subagent terminal text adapters.
