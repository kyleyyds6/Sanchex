# Repository Analysis

## Scope And Method

The repository was inspected directly and through four independent read-only
passes covering runtime architecture, extension mechanisms, tests, and existing
convention files. GitNexus and ABCoder tools are not exposed in this session, so
source and test files are the authority.

## Runtime Architecture

- `main.py:17-35` owns setup, synchronous terminal input, shared message history,
  and printing the final assistant text.
- `agent.py:8-38` exposes `agent_loop` with injected tool schemas and handlers;
  `agent.py:40-91` performs the synchronous model/tool loop.
- `agent.py:60-65` invokes `Stop` hooks for final responses. `agent.py:67-89`
  runs `PreToolUse`, the selected handler, and `PostToolUse` for each tool block.
- `subagent.py:13-16` derives a restricted tool set without `subagent`;
  `subagent.py:34-48` reuses `agent_loop` with isolated message history.
- `state.py:1` defines the process-wide todo list. `config.py:12-22` defines
  process-wide working directory, client, model, and system prompt state.

## Extension Contracts

- `tools.py:119-168` contains Anthropic tool schemas while
  `tools.py:170-174` maps the same names to Python handlers. New tools require
  both entries to stay synchronized.
- `tools.py:104-112` delays the `subagent` import to avoid a module cycle.
- `hooks.py:25-43` stores ordered callback lists for `Setup`,
  `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, and `Stop`. The first
  non-`None` callback result blocks the remaining operation.
- `hooks.py:46-53` makes successful setup process-wide and one-time; a setup
  exception leaves it retryable.
- `hooks.py:121-126` defines the meaningful registration order: permission
  checking precedes tool logging.
- `skills.py:54-76` discovers immediate child directories containing
  `SKILL.md`, preserves each raw manifest, and clears the registry on rescan.
- `skills.py:97-112` rebuilds the global system prompt from that registry.

## Errors, Safety, And Logging

- `tools.py:21-67` catches broad exceptions for file/glob handlers and returns
  `Error: ...` text. `tools.py:10-19` catches only shell timeouts and does not
  represent nonzero exit codes separately.
- `agent.py:81-89` and `hooks.py:39-42` have no shared exception boundary around
  handlers or callbacks; uncaught exceptions stop the loop.
- `hooks.py:56-82` performs command substring checks and workspace-boundary
  confirmation before file tools. Direct handler calls do not get that policy.
- `tools.py:10-16` runs shell commands synchronously with `shell=True`, the
  repository root as `cwd`, a 120-second timeout, and output truncation.
- `hooks.py:85-96` uses ANSI `print` output, agent attribution, a short argument
  preview, and a large-output warning. No structured logging library or log
  levels are configured.

## Tests And Tooling

- `tests/test_skills.py:9-18` uses `unittest.TestCase`, clears
  `skills.SKILL_REGISTRY`, and restores `config.SYSTEM` around every test.
- `tests/test_skills.py:20-75` uses temporary directories and exact assertions
  for manifest scanning, fallback metadata, system prompt refresh, and unknown
  skill errors.
- `requirements.txt:1-2` contains only `anthropic` and `python-dotenv`; pytest is
  not a project dependency.
- No repository `pyproject.toml`, lint, formatter, type-check, coverage, tox,
  nox, pre-commit, or CI configuration was found.
- The working test command is `python -m unittest discover -s tests -p
  "test*.py" -v` when the repository root is available on `PYTHONPATH`.

## Existing Convention Sources

- `AGENTS.md:1-22` contains Trellis operational routing, not Python style rules.
- `.gitignore:1-34` records ignored environment, virtualenv, cache, build, IDE,
  and Trellis-local artifacts.
- `.gitattributes:1-6` configures union merging for Trellis journals.
- No README, CONTRIBUTING, editor configuration, or language-tool convention
  file exists in the repository.

## Spec Implications

- Keep a single backend layer; do not invent route, service, database, or package
  boundaries.
- Add a runtime architecture guide because lifecycle and extension contracts are
  the central project-specific knowledge.
- Remove the database template.
- Treat global-state isolation, dual registries, hook order, and the restricted
  subagent tool set as review-sensitive contracts.
- Describe missing error boundaries, command parsing limits, and unstructured
  logging as current limitations, not as preferred designs.
