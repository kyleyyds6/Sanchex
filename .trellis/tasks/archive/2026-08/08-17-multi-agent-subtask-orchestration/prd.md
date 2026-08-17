# Multi-Agent 子任务编排

## Goal

为 Sanchex 提供受限、可观测的 Multi-Agent 子任务编排能力，让主代理能够把代码调研、实现方案分析和代码审查委派给隔离的叶子子代理，同时通过工具权限、递归深度、执行时间、任务数量和输出长度硬上限控制资源与安全风险。

## Background and confirmed facts

### User request

- 支持 `single`、`parallel`、`chain` 三种执行模式。
- 首批子任务类型覆盖代码调研、实现方案分析和代码审查。
- 子任务必须受到工具权限、递归调用、超时、并发数量和输出长度限制。

### Existing runtime

- `agent.agent_loop(...)` 是主代理与子代理共用的依赖注入边界；运行时同步执行模型请求和工具调用（`agent.py:620-732`）。
- 现有 `subagent.run_subagent_task` 只执行一个字符串任务，并通过从两套 registry 中排除 `subagent` 禁止递归委派（`subagent.py:13-45`）。
- 工具批次按顺序执行，首个失败使同批后续工具调用变为 `batch_aborted`（`agent.py:287-330`）；该语义不等同于跨子任务的失败传播。
- 模型可见的 `subagent` 工具目前只有 `task: string`，工具输入严格拒绝未声明字段，schema 与 handler 必须同步注册（`tools.py:108-178`；`agent.py:155-224`）。
- 工具权限依赖 `PreToolUse` hook；直接调用 handler 不会自动经过权限检查（`hooks.py:48-56,80-111`）。
- 配置、模型 client、技能/hook registry、setup 状态和 todo 是进程级共享状态。当前没有线程、异步任务、队列或并发隔离（后端运行架构规范）。
- 现有默认边界是模型循环 20 次、shell 超时 120 秒、成功工具输出 12,000 字符、错误消息 1,000 字符、审计字符串字段 256 字符（`agent.py:17-19`；`tools.py:12-20`；`context.py:12-17`）。
- `SessionStore` 只保存有界 summary 和 metadata-only 文件事件；没有子任务队列、执行检查点或跨进程恢复契约（`session_store.py:12-20,140-215`）。
- 现有测试覆盖递归排除、权限拒绝、工具超时映射、重试、循环预算、输出截断、上下文脱敏和会话恢复，但未覆盖编排模式、任务级超时、fan-out 上限或 chain 阻塞。

## Requirements

### R1. Public entry points

- 提供可直接导入和测试的程序化编排 API。
- 现有模型可见的 `subagent` 工具转调同一编排核心；`{"task": "..."}` 继续作为 `single` 模式的兼容简写。
- MVP 不新增 CLI 命令、HTTP API 或后台服务。

### R2. Execution modes

- `single` 恰好执行一个子任务。
- `parallel` 表示受控的 fan-out/join：按输入顺序同步执行全部独立子任务，并按输入顺序聚合结果。MVP 不承诺真实的时间重叠执行。
- `chain` 按顺序执行；仅把前一任务的有界成功结果传给下一任务。首个失败后停止执行，并把后续任务标记为 `blocked`。

### R3. Task kinds

- 内置类型为 `research`、`implementation_analysis` 和 `code_review`。
- 每种类型有明确的叶子系统指令，但共享同一安全策略和结果契约。
- 任务 ID 必须非空、最多 256 字符且在一次编排内唯一；任务文本必须非空。

### R4. Tool and recursion policy

- 模型侧默认只开放 `read_file`、`glob`、`load_skill`。
- `write_file`、`edit_file`、`todo_write` 和 `subagent` 在所有 MVP 子任务中始终禁用。
- 受信任的程序化调用方可以显式启用 `bash`；模型工具输入不能启用 `bash` 或提升任何权限。
- 最大递归深度固定为 1。子代理是叶子执行单元，任何再次委派必须在进入第二层模型循环前被结构化拒绝。

### R5. Resource budgets

- 每个叶子任务最多 20 次模型迭代、120 秒执行预算和 12,000 字符结果输出。
- 每个任务输入最多 12,000 字符；受信任调用方只能下调该上限。
- 一次编排最多 6 个任务；MVP 实际同时运行数固定为 1。
- 错误消息最多 1,000 字符，审计字符串字段最多 256 字符。
- 受信任的程序化调用方可以下调数值预算，但不能超过硬上限；模型侧不能修改预算。
- 达到执行期限后不得开始新的模型请求或工具调用。同步调用已经在执行时不做进程级强杀；控制返回后该任务必须报告 `timeout`，不能把迟到文本报告为成功。

### R6. Result and failure contract

- 程序化 API 返回结构化编排结果；模型侧工具返回与之等价的有界紧凑 JSON。
- 每个任务至少包含 ID、类型、状态、稳定 code、有界输出、retryable 信息和可选原因任务 ID/code。
- `parallel` 总是收集全部结果：全部成功为 `success`；成功与非成功混合为 `partial`；无任务成功为 `failure`。
- `chain` 首错停止，未执行任务使用独立的 `chain_blocked`/`blocked` 语义，并携带原因；不得复用工具批次专用的 `batch_aborted`。
- 底层 `timeout`、`tool_error`、`command_blocked`、`user_rejected` 和 `loop_limit` 等诊断码不得被压缩成模糊字符串。

### R7. Context, audit, and lifecycle

- 每个叶子任务使用独立的消息历史和内存 `ConversationContext`；不得共享主 CLI 或兄弟任务的可变上下文。
- chain 只传递前序有界成功输出，不传递完整 prompt、消息历史、工具正文或 audit 记录。
- audit 由调用方持有且仅包含有界生命周期 metadata，不包含任务正文、prompt、工具参数、异常正文或输出正文。
- MVP 只支持当前进程内同步执行，不持久化任务队列、完整提示词、模型原文或工具输出，也不提供跨会话恢复。

### R8. Compatibility, documentation, and tests

- 未使用编排的主代理行为、现有 ReAct 工具协议、hook 顺序和 session 存储格式保持兼容。
- 现有 `run_subagent_task(...)->str` 调用方式保持可用。
- 新增/扩展工具时，`TOOLS` 与 `TOOL_HANDLERS` 始终保持同名配对，延迟导入边界不被破坏。
- 更新后端目录、运行架构、上下文、错误、日志和质量规范，使新契约可执行。
- 使用标准库 `unittest` 覆盖所有模式、边界、失败传播和兼容路径。

## Acceptance criteria

- [ ] AC1: 程序化 API 和 `subagent` 工具都能执行 `single`、`parallel`、`chain`；旧 `{task}` 输入仍能执行单任务。
- [ ] AC2: 三种内置 task kind 均使用独立叶子上下文并返回结构化结果。
- [ ] AC3: 默认叶子 registry 只含 `read_file`、`glob`、`load_skill`；程序化 bash opt-in 不会开放写入、todo 或递归工具；模型输入无法升级权限。
- [ ] AC4: 任何第二层委派在执行前被拒绝，且没有第二层模型请求。
- [ ] AC5: 单次超过 6 个任务、任务输入超过 12,000 字符、ID 超过 256 字符、超过其他硬预算、非法/重复 ID、非法 kind 或空任务均在执行前返回可诊断结果。
- [ ] AC6: 达到 20 次迭代、120 秒期限或 12,000 字符输出边界时，结果保持有界且返回准确状态/code；测试使用 fake clock，不进行真实长等待。
- [ ] AC7: `parallel` 按输入顺序执行并收集所有结果，正确区分 `success`、`partial`、`failure`，单个失败不阻止后续兄弟任务。
- [ ] AC8: `chain` 只传递前序有界成功输出，首错后不再调用 runner，并为所有后续任务生成带 cause 的 `blocked` 结果。
- [ ] AC9: 模型可见聚合结果不超过 12,000 字符，同时保留每个任务的 ID、状态、code、cause 和 retryable metadata。
- [ ] AC10: audit、持久化上下文和会话文件均不包含任务正文、完整 prompt、模型原文、文件正文或 shell 输出；叶子的内存消息历史不会被持久化，也没有新增子任务持久化文件。
- [ ] AC11: 未传 deadline/policy 的现有主代理和子代理路径保持原行为，现有测试套件全部通过。
- [ ] AC12: `python -m unittest discover -s tests -p "test*.py" -v`、相关 `compileall` 和 `git diff --check` 通过。

## Out of scope

- 真实线程/异步/多进程并发以及 `max_concurrency > 1`。
- 深度大于 1 的递归委派、父子预算继承树和模型可配置权限。
- 写代码或修改文件的子代理角色。
- 新 CLI 命令、HTTP 服务、任务队列、后台 worker、跨进程恢复或跨会话续跑。
- 持久化完整提示词、模型响应、工具正文或子任务输出。
- 对已经阻塞的同步模型请求或 handler 做进程级强制取消。

## Deferred items

- 若未来需要真正并发，必须先设计 client、hook、setup、context 和 todo 的并发隔离，并重新定义取消与审计顺序。
- 若未来需要深层委派，必须引入不可由模型伪造的调用树上下文和父级预算继承，并同步更新平台级 `max_depth` guard。
- 若未来需要后台/可恢复任务，应作为独立持久化与队列设计处理，而不是扩展现有 `SessionStore` 保存敏感执行正文。

## Planning status

- Blocking open questions: none.
- Required complex-task artifacts: `prd.md`, `design.md`, and `implement.md` are present.
- Repository evidence is recorded in `research/repository-analysis.md`.
- The task remains in `planning`; implementation requires a subsequent explicit approval of the final planning summary.
