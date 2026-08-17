# 项目模块结构重构设计

## 1. Design Summary

本次重构采用仓库根下的正式 `sanchex/` 包，而不是 `src/sanchex/`。当前用户入口是从仓库根执行 `python main.py`，选择根包可以在不要求 editable install、不修改 `sys.path` 的前提下同时支持：

```text
python main.py
python -m sanchex
import sanchex
```

最终代码按能力组织。主 Agent 与 Subagent 是两个独立深模块，各自拥有 Loop、工具执行状态机和运行状态；两者只共享稳定的消息、tool-use、schema、失败序列化与模型客户端机械层，不共享生命周期控制流。

本任务严格保持行为兼容。独立 Loop 是代码所有权变化，不是执行语义变化。

## 2. Target Structure

```text
.
├── main.py                         # 旧 CLI 兼容入口
├── agent.py                        # 旧主 Agent import 兼容门面
├── context.py                      # 旧 import 兼容门面
├── memory_store.py                 # 旧 import 兼容门面
├── mcp_runtime.py                  # 旧 import 兼容门面
├── orchestration.py                # 旧 import 兼容门面
├── session_store.py                # 旧 import 兼容门面
├── skills.py                       # 旧 import 兼容门面
├── subagent.py                     # 旧 import 兼容门面
├── tools.py                        # 旧 import 兼容门面
├── hooks.py                        # 旧 import 兼容门面
├── state.py                        # 旧 import 兼容门面
├── sanchex/
│   ├── __init__.py
│   ├── __main__.py
│   ├── app.py                      # 唯一 composition root
│   ├── config.py
│   ├── cli/
│   │   ├── loop.py
│   │   ├── memory_commands.py
│   │   └── sessions.py
│   ├── agents/
│   │   ├── protocol/
│   │   │   ├── blocks.py
│   │   │   ├── schema.py
│   │   │   ├── results.py
│   │   │   └── model.py
│   │   ├── main/
│   │   │   ├── loop.py
│   │   │   ├── execution.py
│   │   │   └── runtime.py
│   │   └── subagent/
│   │       ├── loop.py
│   │       ├── execution.py
│   │       ├── policy.py
│   │       └── runtime.py
│   ├── context/
│   │   ├── budget.py
│   │   ├── safety.py
│   │   └── conversation.py
│   ├── memory/
│   │   ├── models.py
│   │   ├── event_log.py
│   │   ├── lifecycle.py
│   │   ├── query.py
│   │   ├── projection.py
│   │   ├── runtime.py
│   │   └── store.py
│   ├── mcp/
│   │   ├── config.py
│   │   ├── connection.py
│   │   ├── result.py
│   │   └── runtime.py
│   ├── orchestration/
│   │   ├── models.py
│   │   ├── policy.py
│   │   ├── scheduler.py
│   │   └── adapter.py
│   ├── tools/
│   │   ├── definition.py
│   │   ├── filesystem.py
│   │   ├── shell.py
│   │   ├── todo.py
│   │   ├── memory.py
│   │   ├── skills.py
│   │   ├── delegation.py
│   │   ├── main_registry.py
│   │   └── subagent_registry.py
│   ├── hooks/
│   │   ├── registry.py
│   │   └── builtins.py
│   ├── skills/
│   │   └── catalog.py
│   └── sessions/
│       └── store.py
└── tests/
    ├── unit/                        # 最终镜像 sanchex 能力包
    └── integration/
```

目标树表达最终所有权，不要求第一步一次创建所有文件。迁移按依赖拓扑逐步完成，每个阶段保持测试通过。

## 3. Module Interfaces

### 3.1 Main Agent

主 Agent 对应用装配层暴露一个深接口：

```python
main_agent = MainAgent(
    client=model_client,
    hooks=hook_runtime,
    tools=main_tool_registry,
    system=system_prompt,
    model=model_id,
)

messages = main_agent.run(MainTurn(
    messages=messages,
    context=session_context,
    max_tokens=8000,
    max_iterations=20,
    audit_log=audit_log,
    deadline=deadline,
))
```

`MainAgent.run` 隐藏模型请求循环、tool batch 状态、重试指纹、deadline 检查、hook 顺序、终止事件和审计记录。`MainTurn.messages` 仍是调用方拥有的可变历史，保持现有原地追加语义。

迁移期 `agent.agent_loop(...)` 保持原签名，内部构造 `MainAgent`/`MainTurn` 并转发；`AgentRunState` 和 `latest_response_text` 保持可导入。

### 3.2 Subagent

Subagent 对 orchestration 暴露一个任务级深接口：

```python
subagent = Subagent(
    client=model_client,
    hooks=hook_runtime,
    tools=subagent_tool_registry,
    system_factory=subagent_system_factory,
)

result = subagent.run(SubagentTask(
    task=task,
    kind=kind,
    allowed_tools=allowed_tools,
    max_iterations=max_iterations,
    max_task_chars=max_task_chars,
    max_output_chars=max_output_chars,
    deadline=deadline,
    audit_log=audit_log,
))
```

`Subagent.run` 隐藏一次性消息历史、独立 `SubagentLoop`、policy 校验、Relevant Memory Set 隔离、受限工具、deadline 和 `SubagentExecution` 结果归一化。

`SubagentLoop` 不导入或调用 Main Loop，也不复用 Main 的 RunState。它必须独立实现当前相同的模型/tool 循环语义，包括：

- Setup hook 在进入循环前运行；
- `agent_context` 正确标记 subagent 名称；
- PreToolUse、PostToolUse 和 Stop hook 顺序不变；
- tool ID、schema、handler、retry、batch abort 和 failure envelope 不变；
- deadline 检查位置、late response 处理、loop limit 和最终文本语义不变；
- audit 元数据和 Context 工具事件不变。

迁移期保留 `execute_subagent_task(...) -> SubagentExecution` 和 `run_subagent_task(...) -> str`。原有测试需要 patch 的 `subagent.agent_loop` 名称可临时指向 Subagent 自己的 Loop 入口，不得指向 Main Loop。

### 3.3 Shared Protocol Mechanics

共享代码只包含无 Agent 策略的机械规则：

- response block 的 mapping/attribute 读取；
- canonical tool input 和基础 schema 校验；
- tool failure、batch-aborted 与 terminal event 序列化；
- `latest_response_text` 等纯消息读取；
- 模型客户端 Protocol 与 Anthropic adapter；
- 文本脱敏和有界输出。

共享模块不得出现 `main/subagent` 模式字段、Memory 策略、工具 allowlist、生命周期顺序或对任一 Loop 的反向导入。两个 Loop 的 wire-level 契约通过共同契约测试保持一致，而不是通过继承保持一致。

## 4. Tool Registration And Cycle Removal

工具实现与工具可用性分离：

```text
tool implementation -> ToolDefinition(schema, handler)
                     -> build_main_registry(...)
                     -> build_subagent_registry(...)
```

`build_main_registry` 明确列出全部 built-in tools，并接收 app 注入的 delegation handler；MCPRuntime 只在主 Agent 装配阶段合并动态 MCP tools。

`build_subagent_registry` 明确列出：

```text
restricted: read_file, glob, load_skill
trusted:    read_file, glob, load_skill, bash
```

它不能从主注册表运行时过滤，也不能包含 write/edit/todo/delegation/memory/MCP。

`app.py` 的装配顺序为：

```text
shared tool implementations
  -> subagent registry
  -> Subagent
  -> Orchestrator
  -> delegation handler closure
  -> main registry
  -> optional MCP merge
  -> MainAgent
  -> CLI
```

因此 `tools` 不再导入 `orchestration`，`orchestration` 不再间接回到 `tools`，并删除当前为打断循环而存在的函数内导入。

## 5. Dependency Direction

```text
cli -> app
app -> main agent + orchestration + registries + runtime adapters
orchestration -> subagent interface
main agent -> protocol + context + hooks interface + main registry
subagent -> protocol + isolated context + hooks interface + subagent registry
registries -> tool implementations
memory/mcp/sessions/skills -> context.safety where required
protocol/context/memory/mcp/sessions -X-> cli/app/agent loops
```

包级 `__init__.py` 只导出稳定接口，不聚合内部 helper，避免制造隐式导入和 import-time 副作用。

## 6. Compatibility Strategy

### 6.1 Root Module Identity

根兼容模块不能简单使用 `from sanchex... import *`，否则测试或调用方 patch `config.client`、`agent.time.monotonic` 等模块属性时会形成两个状态副本。

兼容层必须让旧模块名解析到规范实现的同一个模块对象，或者提供经过测试的双向状态代理。优先采用 `sys.modules` 模块别名，并增加以下断言：

```python
import config
import sanchex.config
assert config is sanchex.config
```

`main.py` 是脚本入口例外：它只调用 `sanchex.app.run_cli()`，不承担运行时实现。

### 6.2 Preserved Contracts

- `python main.py`、`python -m sanchex` 均可启动；
- 现有根模块 imports 和重要符号保持可用；
- `config.WORKDIR` 仍在 import 时捕获进程启动目录；环境和 client 初始化语义不变；
- hook import-time 注册和顺序不变；
- memory JSONL、Markdown、session JSON 与 `.sanchex` 路径不变；
- MCP 公共名、结果裁剪、timeout 和关闭语义不变；
- tool schema/handler 名称与返回字符串不变；
- orchestration single/parallel/chain、递归、aggregate 和 audit 语义不变。

## 7. Data Flows

### 7.1 Main Turn

```text
CLI input
  -> exact /memory handling OR UserPromptSubmit hook
  -> Relevant Memory Set replacement
  -> MainAgent.run
  -> ConversationContext request copy
  -> model adapter
  -> Main tool execution + hooks
  -> caller-owned history
  -> CLI output + SessionStore save
```

### 7.2 Subagent Task

```text
delegation tool
  -> Orchestrator policy/scheduler
  -> Subagent.run
  -> task validation + dedicated registry
  -> isolated Memory runtime/context
  -> independent SubagentLoop
  -> bounded SubagentExecution
  -> aggregate JSON
  -> Main tool result
```

## 8. Testing Strategy

现有标准命令保持：

```text
python -m unittest discover -s tests -p "test*.py" -v
```

新增测试分为：

- Characterization：迁移前锁定主/子 Loop 当前工具批次、deadline、hook 和错误行为；
- Contract：同一组 wire-level 用例分别运行在 Main Loop 与 Subagent Loop，验证相同协议而不要求共享实现；
- Isolation：Subagent 工具注册表、Memory ContextVar、Relevant Memory Set 和递归调用始终隔离；
- Import：规范包导入无环，旧根模块与规范模块身份一致；
- Entry：`python main.py` 与 `python -m sanchex` 走同一 app 入口；
- Persistence：旧 memory/session fixtures 在新结构下重放结果不变；
- Composition：app 组装后的 main registry、subagent registry 和 MCP registry 互不污染。

没有配置 linter、formatter、type checker 或 pytest，因此本任务不得声称这些检查通过。

## 9. Migration And Rollback

迁移遵循“先保持文件内容的一对一归属，再拆实现”的原则。每个阶段必须通过完整测试后才能进入下一阶段；失败时只回退当前阶段，不让半迁移 import 图继续扩散。

根兼容门面在本任务内保留，不安排删除。移除兼容门面属于未来独立破坏性任务。

Memory 和 MCP 拆分分别单独设回滚点，因为它们包含持久化与外部资源生命周期；任一模块拆分未通过完整回归时，保留包路径但恢复单文件内部实现。

## 10. Alternatives Considered

### Shared BaseAgentLoop

拒绝。共享基类会让两套生命周期通过 override、flag 和隐式调用顺序重新耦合，接口接近实现复杂度，属于浅模块。

### One Generic Loop With Mode Flags

拒绝。`is_subagent`、`restricted=True` 或策略矩阵会使权限和行为差异分散在同一状态机中，降低可读性，并增加遗漏分支的风险。

### Completely Duplicated Protocol Code

拒绝。两套 Loop 可以复制策略控制流，但 tool failure、schema 和 terminal wire format 必须共享纯机械实现或共同契约测试，否则行为兼容会随时间漂移。

### `src/sanchex` Layout

本次拒绝。它需要安装步骤或启动路径改造，会改变当前 `python main.py` 的零安装运行方式。根 `sanchex/` 包已能提供清晰所有权和 `python -m sanchex` 入口。

### Immediate Removal Of Root Modules

拒绝。现有生产代码、141 个测试和潜在调用方依赖顶层 import；本任务通过模块身份兼容门面降低迁移风险。

## 11. Task Shape

本任务不拆为 Trellis 子任务。各阶段共享同一 import 图、兼容门面和行为回归基线，存在严格先后依赖，不是可独立验收的并行交付物；使用单任务内的阶段性质量门和回滚点更清晰。
