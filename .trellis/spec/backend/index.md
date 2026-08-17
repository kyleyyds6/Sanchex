# Sanchex Backend Guidelines

Sanchex is a synchronous Python coding agent. Its canonical runtime lives in
the root-level `sanchex/` package, compatibility modules live at the repository
root, and standard-library tests live under `tests/`. These guidelines describe
the behavior and boundaries that exist in this repository; they are not a
proposal for a web-service architecture.

## Guidelines Index

| Guide | Use it for |
| --- | --- |
| [Directory Structure](./directory-structure.md) | Capability packages, compatibility modules, test placement, imports, and naming. |
| [Runtime Architecture](./runtime-architecture.md) | Model/tool flow, lifecycle hooks, setup, skills, and subagents. |
| [Context Management](./context-management.md) | Request budgets, summaries, tool output limits, file events, and session recovery. |
| [Structured Memory](./structured-memory.md) | Cross-session memory events, review lifecycle, retrieval, provenance, and prompt injection. |
| [Error Handling](./error-handling.md) | Tool results, hook blockers, shell/file safety, and exception boundaries. |
| [Logging Guidelines](./logging-guidelines.md) | Console hook output, agent attribution, previews, and sensitive data. |
| [Quality Guidelines](./quality-guidelines.md) | Types, global-state isolation, tests, validation, and review gates. |

There is no database or ORM layer in the current repository, so database
guidance is intentionally not included.

## Pre-Development Checklist

- Identify the owning capability package in [Directory Structure](./directory-structure.md)
  before adding a file or growing a registry or lifecycle module.
- Read [Runtime Architecture](./runtime-architecture.md) for any change that
  touches `agent_loop`, a tool, a hook, skill discovery, setup, or a subagent.
- Read [Context Management](./context-management.md) before changing request
  assembly, tool output limits, summaries, file events, or CLI session state.
- Read [Structured Memory](./structured-memory.md) before changing memory
  schemas, lifecycle transitions, `/memory` commands, retrieval, or injection.
- Read [Error Handling](./error-handling.md) before changing file/shell tools,
  permission checks, or the string returned to the model after a failure.
- Read [Logging Guidelines](./logging-guidelines.md) before adding console
  output or exposing tool arguments in a hook.
- Read [Quality Guidelines](./quality-guidelines.md) before changing a global
  registry, configuration value, tool schema, or test fixture.
- Search for existing symbols and registrations before introducing a new helper,
  constant, or event. The project stores several contracts in module-level
  registries, so duplicate definitions are easy to miss.

## Quality Check

- Every main tool is one `ToolDefinition`, the generated `TOOLS` and
  `TOOL_HANDLERS` names match, and the independent subagent catalog still
  excludes delegation, mutation, memory, and MCP tools.
- Main and subagent loop modules do not import or call one another; comparable
  wire-level behavior is protected by contract tests instead of shared control
  flow.
- Hook registration order remains intentional: permission checks run before
  logging, and a non-`None` hook result still blocks the operation.
- New tests restore `skills.SKILL_REGISTRY`, `config.SYSTEM`, and any other
  mutable module state they change.
- Error text and tool-result shapes remain compatible with the model loop unless
  the task explicitly changes that contract.
- Console output does not reveal secrets, full prompts, or unbounded tool data.
- Run the repository's actual test command from the root:
  `python -m unittest discover -s tests -p "test*.py" -v`.
- Do not claim lint, formatting, type-check, coverage, or pytest success: no
  repository configuration or dependency currently provides those checks.
