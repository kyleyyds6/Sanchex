# 项目模块结构重构实施计划

## Implementation Outcome (2026-08-17)

Status: implementation and quality verification complete; commit remains a
separate user-confirmed step.

- [x] Canonical root-level `sanchex/` package, compatibility module aliases,
  and equivalent `main.py` / `python -m sanchex` entry points.
- [x] Independent MainAgent and Subagent loops, run states, execution states,
  and public one-turn/one-task interfaces with no cross-loop imports.
- [x] Explicit main/subagent tool catalogs built from paired
  `ToolDefinition` registrations; the leaf catalog is not filtered from main.
- [x] Capability ownership for CLI, context, memory, MCP, orchestration,
  sessions, skills, hooks, and tools, with package-level stable exports.
- [x] Compatibility and contract tests for module identity, entry points,
  hooks, todo state, registry isolation, and both independent loops.
- [x] README and backend code-specs updated; canonical import graph verified
  acyclic; full standard-library test suite passed.

The target tree in `design.md` described ownership, not a quota of files. The
implementation deliberately keeps four consistency/resource boundaries deep:

- JSONL replay plus atomic memory lifecycle mutation remains in `MemoryStore`;
  immutable models, runtime scope, codec, and projection are separate.
- MCP connection ownership and the asyncio thread bridge remain together in
  `MCPRuntime`; pure config and result normalization are separate.
- `SessionStore` remains one atomic persistence boundary.
- Small hook and skill modules remain cohesive instead of creating registry or
  built-in placeholder files.

Tests remain in `tests/test_<area>.py` because the existing discovery command
already provides clear ownership and moving them would add churn without a new
test runner boundary.

## Preconditions

- [ ] 用户审阅并批准 `prd.md`、`design.md` 和本计划。
- [ ] 批准后运行 `task.py start`，在此之前不修改产品代码。
- [ ] Phase 2 开始前加载 `trellis-before-dev`，重新读取任务产物和相关 backend specs。
- [ ] 记录实施前 `git status`，保留用户已有改动，不混入本任务。
- [ ] 运行完整基线：`python -m unittest discover -s tests -p "test*.py" -v`。

## Stage 0: Characterize Current Contracts

- [ ] 为 Main Loop 与当前 Subagent 路径补齐共享 wire-level 行为用例：schema、unknown tool、handler missing、retry、duplicate、batch abort、deadline、loop limit、Stop hook。
- [ ] 补齐 hook 注册/阻断/ContextVar 生命周期测试。
- [ ] 补齐 `CURRENT_TODOS` 状态和测试隔离行为。
- [ ] 增加 legacy 根模块 import/patch 行为的 smoke test。
- [ ] 增加旧 memory/session fixture 的 replay/load 基线。
- [ ] 运行完整测试并保存通过结果；失败时停止，不进入包迁移。

Rollback point: 此阶段只增加测试，可独立撤回测试变更。

## Stage 1: Establish The Canonical Package

- [ ] 创建 `sanchex/__init__.py`、`sanchex/__main__.py` 和 `sanchex/app.py`。
- [ ] 按依赖拓扑将现有模块一对一迁入 `sanchex/`，暂不拆分内部职责：
  1. context/state/config
  2. memory_store/session_store/mcp_runtime
  3. skills/hooks
  4. agent/tools
  5. subagent/orchestration
  6. main CLI assembly
- [ ] 每组迁移后更新包内相对导入并运行相关测试。
- [ ] 将根模块替换为模块身份兼容门面；验证 patch 全局状态仍影响规范实现。
- [ ] 让根 `main.py` 和 `python -m sanchex` 调用同一 `sanchex.app.run_cli`。
- [ ] 保持 import-time side effects、WORKDIR、MODEL/SYSTEM、hooks 与 registries 的当前时机。
- [ ] 运行完整测试。

Rollback point: 若模块身份或入口兼容失败，恢复一对一根模块实现，不开始后续职责拆分。

## Stage 2: Separate Tool Definitions And Registries

- [ ] 引入 `ToolDefinition` 或等价内部表示，把 schema 与 handler 作为同一注册单元维护。
- [ ] 将 filesystem、shell、todo、memory、skills、delegation 工具实现按所有权迁入 `sanchex/tools/`。
- [ ] 实现显式 `build_main_registry`，保持所有 built-in 名称、schema 和 handler 返回形状。
- [ ] 实现显式 `build_subagent_registry`，restricted/trusted 集合必须精确匹配现有契约。
- [ ] 让 app 注入 orchestration delegation handler，删除 tools 对 orchestration 的函数内导入。
- [ ] 保持 MCP 只合并到 main registry 的深拷贝快照。
- [ ] 新增 registry 对齐、隔离、无 MCP/Memory/递归工具和 import-cycle 测试。
- [ ] 运行完整测试。

Rollback point: 保留新 package 路径，但可恢复单文件 `tools` registry 实现。

## Stage 3: Create Independent Main And Subagent Loops

- [ ] 从当前 `agent.py` 提取无策略的 protocol mechanics：blocks、schema、failure/terminal serialization、model adapter。
- [ ] 将现有 Loop 行为迁入 `sanchex/agents/main/`，实现 `MainAgent.run(MainTurn)`。
- [ ] 保留 `agent.agent_loop` 原签名兼容 adapter。
- [ ] 在 `sanchex/agents/subagent/` 独立实现 `SubagentLoop` 和自己的 run state/tool execution state；禁止导入 Main Loop 或 Main RunState。
- [ ] 让 `Subagent.run(SubagentTask)` 负责 policy、isolated context、专属 registry 和 `SubagentExecution` 归一化。
- [ ] 保留 `execute_subagent_task` 与 `run_subagent_task` 兼容 adapter。
- [ ] 用相同 characterization/contract cases 分别验证两个 Loop 的当前 wire-level 行为。
- [ ] 验证 Setup、PreToolUse、PostToolUse、Stop、deadline、late response、audit 和 context event 顺序无变化。
- [ ] 验证 Main 和 Subagent 任一 Loop 模块都不导入另一方。
- [ ] 运行完整测试。

Rollback point: 若独立 Subagent Loop 存在语义差异，保留 package/registry 成果并恢复旧 Loop adapter，修正契约后再继续。

## Stage 4: Split Context And Session Ownership

- [ ] 从原 context 实现提取 `safety.py`：redaction、source/path/output bounds。
- [ ] 提取 `budget.py`：message grouping、priority、summary 和 request planning 纯算法。
- [ ] 保留 `ConversationContext` 在 `conversation.py` 作为组合 facade，公共构造和方法不变。
- [ ] 将 `SessionStore` 迁入 `sessions/store.py`，保持路径、版本、legacy fallback 和原子写入语义。
- [ ] 保持 Memory block replacement/clearing、非持久化和 Subagent isolation。
- [ ] 运行 context、session、agent、subagent focused tests，再运行完整测试。

Rollback point: 可让 facade 重新指向未拆分实现，不改 persisted state。

## Stage 5: Split Memory Internals

- [ ] 将 immutable models/normalization 移入 `memory/models.py`。
- [ ] 将 JSONL decode/replay/commit/atomic replace 移入 `memory/event_log.py`。
- [ ] 将 propose/approve/reject/archive/expiry 移入 `memory/lifecycle.py`。
- [ ] 将 scoring/search/prompt retrieval 移入 `memory/query.py`。
- [ ] 将 Markdown render/sync 移入 `memory/projection.py`。
- [ ] 保留 `MemoryStore` 作为 `memory/store.py` 的稳定深接口，并保持 runtime ContextVar 独立模块。
- [ ] 对已有 JSONL/Markdown fixtures 做字节和 projection 回归；不得重写或迁移用户数据。
- [ ] 运行 memory、tools、context、main-session、subagent focused tests，再运行完整测试。

Rollback point: JSONL mutation 或 replay 有任何差异时，恢复单文件内部实现；不得用数据迁移修补代码回归。

## Stage 6: Split MCP Internals

- [ ] 将配置展开、校验与 diagnostics 移入 `mcp/config.py`。
- [ ] 将 SDK/async owner thread adapter 移入 `mcp/connection.py`。
- [ ] 将 schema/public-name/result normalization 移入 `mcp/result.py`。
- [ ] 保留 `MCPRuntime` 在 `mcp/runtime.py`，保持同步外部接口和私有异步生命周期。
- [ ] 验证 SDK context 在同一 owner task 进入/退出、partial startup、timeout、collision、bounded result 和 repeated close。
- [ ] 运行 MCP、main-session、tools、subagent registry focused tests，再运行完整测试。

Rollback point: 连接或关闭时序有差异时，恢复单文件 MCP 内部实现；不改变配置格式。

## Stage 7: Finish Remaining Ownership Moves

- [ ] 将 hooks registry/built-ins、skills catalog、orchestration models/policy/scheduler/adapter 和 CLI memory/session helpers迁入目标能力包。
- [ ] 保持 hook 注册顺序、skill registry first-wins、orchestration modes/limits/audit 和 CLI exact-command 行为。
- [ ] 将测试逐步整理为 `tests/unit` 与 `tests/integration`；测试移动必须与 discovery 命令兼容。
- [ ] 搜索并消除生产代码对旧根模块的内部导入；旧根模块只供兼容调用方使用。
- [ ] 运行 import-cycle/static forbidden-import 测试和完整测试。

## Stage 8: Documentation And Final Verification

- [ ] 更新 README 的目录说明与两个等价启动命令。
- [ ] 更新 `.trellis/spec/backend/directory-structure.md` 的模块所有权和 import direction。
- [ ] 更新 runtime/context/memory/MCP/quality specs 中的路径与双 Loop 契约，不改变行为描述。
- [ ] 检查 `CONTEXT.md` 领域术语仍被正确使用。
- [ ] 搜索旧路径、旧 import 和过时架构描述，区分兼容门面与遗漏引用。
- [ ] 运行完整测试：`python -m unittest discover -s tests -p "test*.py" -v`。
- [ ] 不报告未配置的 lint、format、type-check、coverage 或 pytest。
- [ ] 运行 `trellis-check` 做全范围规范与实现核验。

## Final Acceptance Review

- [ ] Main Agent 与 Subagent Loop 实现互不导入、互不调用。
- [ ] 两套 Loop 的现有 wire-level 行为由共同契约测试锁定。
- [ ] Subagent registry 静态受限且无 MCP/Memory mutation/写入/递归工具。
- [ ] 正常生产导入图无循环且不依赖 lazy import 解环。
- [ ] 根 imports、`python main.py` 和 `python -m sanchex` 兼容。
- [ ] 旧 memory/session 文件可读取且结果不变。
- [ ] 全部测试通过，文档与目录一致，Git diff 只包含本任务范围。
