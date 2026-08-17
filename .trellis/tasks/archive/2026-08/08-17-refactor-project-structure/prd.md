# 重构项目模块结构

## Goal

将当前仓库根目录平铺的 Python 运行时重构为按能力组织、依赖方向清晰、便于人类和 Agent 阅读与扩展的包结构，同时保持现有可观察行为和持久化数据兼容。

## Background

- 当前运行时由 13 个仓库根模块组成，核心职责集中在 `agent.py`、`context.py`、`memory_store.py` 和 `mcp_runtime.py`。
- `.trellis/spec/backend/directory-structure.md:5` 将现状定义为扁平单仓库结构，并明确只有经过专门规划的 package migration 才应改变该结构。
- `tools.py:124` 通过延迟导入维持 `tools -> orchestration -> subagent -> tools` 的循环敏感依赖链。
- `subagent.py:6` 当前直接复用 `agent.agent_loop`；目标设计要求主 Agent 与 Subagent 各自拥有独立循环和清晰接口。
- 当前标准测试基线为从仓库根运行的 141 个 `unittest` 用例。

## Requirements

- R1. 引入正式的 `sanchex` Python 包，并按 CLI、主 Agent、Subagent、上下文、记忆、MCP、工具、技能、hooks 和 session 等能力组织模块。
- R2. 主 Agent Loop 与 Subagent Loop 必须是两个独立实现，不使用共享基类、模式开关或 `is_subagent` 分支复用控制流。
- R3. 两套 Loop 可以共享稳定的机械层，包括模型客户端适配、消息数据结构、tool-use 配对规则、基础 schema 校验、脱敏和输出裁剪，但不得共享各自的生命周期、停止条件或状态机。
- R4. 主 Agent 独占 CLI `UserPromptSubmit`、长期会话、Relevant Memory Set 注入、MCP 动态工具和主会话上下文压缩策略；两套 Loop 仍分别保持当前的 Setup、PreToolUse、PostToolUse、Stop 和 agent attribution 行为。
- R5. Subagent 独占一次性任务输入、受限工具集合、递归/深度约束、deadline 和结构化结果协议。
- R6. 主 Agent 与 Subagent 的工具注册表必须分别组装；可以复用具体工具实现，但 Subagent 权限不能通过运行时过滤主注册表来隐式形成。
- R7. 应消除当前循环敏感依赖，使模块导入方向可以静态理解，不依赖延迟导入来避免循环。
- R8. 重构必须分阶段进行，先完成包迁移与兼容门面，再按能力逐步拆分大型模块；不得在单一步骤同时完成全仓移动、职责拆分和旧接口删除。
- R9. `MemoryStore`、`MCPRuntime`、`ConversationContext` 等现有重要入口在迁移期间应通过稳定门面保持可用，内部实现可逐步拆分。
- R10. 更新 README、Trellis backend 结构规范和相关架构文档，使文档与最终代码结构一致。
- R11. 本次重构严格保持现有外部行为和 Agent 执行语义；主 Agent 与 Subagent 的独立 Loop 只改变代码所有权和内部组织，不改变工具批处理、超时、错误、hook、上下文或结果协议。

## Constraints

- 结构重构不得改变 memory JSONL 事件格式、Markdown 投影含义、session 文件位置或恢复语义。
- MCP 公共工具名、schema/handler 对齐规则、连接关闭语义和错误结果边界必须保持兼容。
- Hook 注册顺序、阻断语义和敏感数据保护不得弱化。
- 不创建 `utils`、`common`、`services` 等缺少明确所有权的兜底目录。
- 不以文件行数作为唯一拆分依据；拆分依据是独立的变化原因和清晰的模块接口。

## Acceptance Criteria

- [x] 存在可安装或可通过 `python -m sanchex` 启动的正式包入口。
- [x] 主 Agent 和 Subagent 分别通过各自单一入口运行，且任何一方都不导入另一方的 Loop 实现。
- [x] Subagent 无法获得 MCP、任何 memory tool、写入工具、递归 delegation 或其他未明确允许的工具。
- [x] 生产模块不存在导入环；正常启动不依赖为打断循环而设置的函数内导入。
- [x] 现有 141 个测试在迁移期间持续通过，并为包导入、双 Loop 接口、工具隔离、hook 生命周期和 todo 状态增加回归测试。
- [x] 旧 memory/session 文件可由重构后的代码读取，重放和查询结果不变。
- [x] 现有 CLI、MCP、memory、skills 和 session 用户行为保持兼容，除非后续明确批准行为变更。
- [x] README 与 `.trellis/spec/backend/` 已更新为新的目录、依赖方向和测试命令。

## Out of Scope

- 更换 Anthropic SDK、MCP SDK 或现有同步运行模型。
- 引入数据库、Web 服务、异步主 Agent Loop 或新的用户界面。
- 借结构重构顺便增加新的 Agent 能力、memory 事件类型或 MCP transport。
