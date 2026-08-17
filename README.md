# Sanchex

Sanchex is a synchronous command-line coding agent with built-in tools, optional
MCP tool extensions, and on-demand local Skill loading.

Install dependencies and start the CLI from the project directory:

```powershell
python -m pip install -r requirements.txt
python -m sanchex
```

Existing integrations may continue to use `python main.py`. It is a
compatibility launcher that dispatches to the same `sanchex.app` entry point.

## Architecture

The canonical implementation lives in the `sanchex/` package. Root modules
such as `agent.py`, `tools.py`, and `memory_store.py` are compatibility aliases
for existing imports; new code should import from the capability packages.

Main-agent and subagent execution are deliberately independent. Each owns its
own loop, run state, lifecycle ordering, and tool execution state. They share
only stable mechanics such as context bounds and tool definitions, so a
subagent can evolve without adding mode flags or branches to the main loop.

```text
sanchex/
  app.py                    CLI composition root
  agents/main/              MainAgent and main loop
  agents/subagent/          Subagent and independent leaf loop
  cli/                      Memory commands and session migration helpers
  context/                  Conversation facade, budgets, and safety bounds
  memory/                   Models, runtime scope, projection, and event store
  mcp/                      Config/result adapters and connection runtime
  orchestration/            Models, policy, model adapter, and scheduler
  tools/                    Tool definitions and explicit main/subagent registries
  hooks/  sessions/  skills/
```

The main registry contains all built-ins and may receive MCP tools at startup.
The subagent registry is a separate explicit catalog: restricted leaves get
`read_file`, `glob`, and `load_skill`; trusted programmatic policy may also add
`bash`. It is never derived by filtering the main registry.

## MCP tools

MCP configuration is optional. By default Sanchex reads
`.sanchex/mcp.json`, or `<SANCHEX_HOME>/mcp.json` when `SANCHEX_HOME` is set.
The local file is ignored by Git because headers and environment values may be
secret.

```json
{
  "mcpServers": {
    "local-tools": {
      "transport": "stdio",
      "command": "python",
      "args": ["-m", "example_mcp_server"],
      "cwd": ".",
      "env": {
        "SERVICE_TOKEN": "${LOCAL_SERVICE_TOKEN}"
      },
      "connectTimeoutSeconds": 10,
      "toolTimeoutSeconds": 60
    },
    "remote-search": {
      "transport": "streamable-http",
      "url": "https://example.test/mcp",
      "headers": {
        "Authorization": "Bearer ${SEARCH_TOKEN}"
      },
      "connectTimeoutSeconds": 10,
      "toolTimeoutSeconds": 60
    }
  }
}
```

`transport` may be omitted when an entry contains exactly one of `command` or
`url`. `${NAME}` placeholders are expanded from the process environment in
commands, arguments, working directories, URLs, headers, and stdio environment
values. A missing placeholder or invalid server entry disables only that
server; healthy MCP servers and built-in tools remain available.

Connect/discovery timeout defaults to 10 seconds and tool calls default to 60
seconds. Both are configurable per server from above zero through 300 seconds.
Discovered tools use stable public names such as
`mcp__remote-search__search`. Names are normalized and collisions are skipped,
never silently overwritten. Tool calls are synchronous at the agent boundary;
timeouts become retryable tool errors, and binary image/audio content is
represented only by metadata.

Servers and tools are discovered once when the CLI starts. Restart Sanchex
after changing `mcp.json` or an MCP server's tool list. MCP tools are exposed to
the main agent only; restricted subagents keep their existing allowlists.

## Skills

Sanchex indexes local Skills without injecting every `SKILL.md` body into the
system prompt. Default roots, in priority order, are:

1. `<workdir>/skills`
2. `<workdir>/.agents/skills`
3. Paths from `SANCHEX_SKILL_DIRS`

Separate additional roots with the platform path separator (`;` on Windows,
`:` on POSIX). Relative paths resolve from the current working directory.
Each immediate child directory is a Skill and must contain `SKILL.md`:

```text
skills/
  code-review/
    SKILL.md
```

Discovery order is deterministic. If two manifests declare the same name, the
first root wins and startup reports a bounded diagnostic. Unreadable manifests
are skipped independently.

The base prompt contains only a bounded catalog preview. The main agent uses
`list_skills(query, offset, limit)` to search and page through metadata, then
`load_skill(name, offset)` to load one bounded instruction chunk at a time.
