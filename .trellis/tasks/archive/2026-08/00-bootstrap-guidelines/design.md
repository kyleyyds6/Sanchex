# Design: Sanchex Trellis Spec Bootstrap

## Architecture Context

The project is one synchronous runtime with a flat module layout. Its primary
control flow is:

```text
terminal input (`main.py`)
  -> shared message history
  -> `agent.agent_loop`
  -> Anthropic response
  -> ordered pre-tool hooks
  -> injected tool handler
  -> post-tool hooks
  -> tool result appended to history
  -> next model call or final terminal output
```

The same `agent_loop` drives the main agent and the restricted subagent. Global
configuration, registries, setup state, and todos are process-wide rather than
session-scoped, so initialization order and test cleanup are part of the current
runtime contract.

## Spec Boundaries

| Spec file | Ownership |
| --- | --- |
| `index.md` | Navigation plus pre-development and quality gates. |
| `runtime-architecture.md` | End-to-end lifecycle, module boundaries, tool/hook/skill extension contracts, and subagent constraints. |
| `directory-structure.md` | Current root-module and test layout, naming, import direction, and file placement. |
| `error-handling.md` | Tool error strings, hook blocking, uncaught boundaries, path/command safety, and caller expectations. |
| `logging-guidelines.md` | Current ANSI console hooks, agent attribution, safe argument previews, and absence of structured logging. |
| `quality-guidelines.md` | Typing/style patterns, global-state isolation, authoritative tests, validation commands, and review checks. |

`database-guidelines.md` will be deleted. The project has no persistence layer,
and a document that only says "not used" would add no coding guidance.

## Contracts To Preserve

- `agent.agent_loop` accepts tool schemas and handler mappings by injection so
  main and subagent execution can share one loop without importing CLI entry
  modules.
- `hooks.trigger_hooks` executes callbacks in registration order and treats the
  first non-`None` result as a blocker.
- A tool is usable only when its Anthropic schema in `tools.TOOLS` and callable
  entry in `tools.TOOL_HANDLERS` agree.
- `skills._scan_skills` discovers one `SKILL.md` per immediate child directory,
  preserves raw manifest content, and refreshes `config.SYSTEM` during setup.
- `subagent.SUBAGENT_TOOLS` omits the `subagent` tool to prevent recursive
  delegation.
- Current tool failures are returned as text beginning with `Error:` where the
  handler catches the exception; they are not a typed exception hierarchy.

## Evidence Strategy

Important rules will cite real paths and symbol names. Short code shapes may be
included only when they clarify a dual-registration or lifecycle contract. The
specs will explicitly label unconfigured tooling and current limitations rather
than inventing preferred frameworks.

## Compatibility And Migration

This is documentation-only. No runtime behavior, dependency, environment
variable, test, or generated platform configuration changes. Future Trellis
tasks can opt into the completed backend specs through their context manifests.

## Risks And Mitigations

- **Aspirational drift:** every normative statement must point to a real source,
  test, or repeated pattern; unsupported improvements remain limitations.
- **Stale navigation:** final verification compares `index.md` links with the
  actual backend spec file set.
- **False tooling claims:** verification records only commands demonstrated in
  this repository and states when lint/type tooling is absent.
- **Scope leakage:** the final diff must be limited to `.trellis/spec/backend/`
  and `.trellis/tasks/00-bootstrap-guidelines/`.

## Rollback

Because the change is documentation-only, rollback is the removal of the new
runtime guide and restoration of the previous backend scaffold. Product runtime
files require no rollback action.
