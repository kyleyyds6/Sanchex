# Implement ReAct execution loop

## Goal

将模型工具选择、参数校验、风险确认、工具执行和结果回填组织成稳定、可审计的同步 ReAct 循环。单个工具异常应变成模型可消费的结构化结果，而不是破坏消息历史或让整个 Python 会话崩溃。

## Background

- `agent.py:40-91` 的 `_agent_loop` 已通过 `while True` 驱动多轮模型响应，并将每个 assistant `tool_use` 与后续 user `tool_result` 回填关联起来。
- `agent.py:72-89` 当前直接执行 `PreToolUse`、handler 和 `PostToolUse`；未知工具仅返回 `Unknown: <name>`，参数、hook 或 handler 异常可能逃逸并终止循环。
- `hooks.py:34-43` 保证 hook 按注册顺序执行，并以首个非 `None` 返回值阻止操作；`hooks.py:60-82` 负责 deny-list、破坏性命令和工作区外访问确认。
- 工具 schema 与 handler 分别注册在 `tools.py:119-168` 和 `tools.py:170-174`，多个 handler 通过 `Error: ...` 文本表达预期失败。
- 现有测试只覆盖技能系统，没有覆盖主循环、工具分发、权限结果或消息回填。

## Requirements

### R1. ReAct 生命周期与消息配对

每个工具调用按以下顺序处理：识别与重复 ID 检查、参数规范化与语义重复检测、注册表和 schema 校验、`PreToolUse` 风险决策、handler 执行、`PostToolUse`、结果封装、消息回填。每个 assistant `tool_use_id` 必须恰好对应一个 user `tool_result`；未执行的调用也不得缺少结果。

### R2. 结构化失败协议

未知工具、缺失 handler、参数错误、用户拒绝、deny-list 拦截、hook 异常、handler 异常、旧式 handler 错误、重复调用和批次中止必须产生统一失败对象。对象至少包含 `status`、`code`、`tool`、`tool_use_id`、最长 1000 字符的 `message`、`retryable` 和当前迭代；超长消息使用末尾 `...` 确定性截断，关联失败可附带 `cause_tool_use_id` 和 `cause_code`。

失败对象序列化为 JSON 字符串放入原有 `tool_result.content`，同时设置 Anthropic SDK 原生 `is_error=True`。成功结果继续使用 handler 原始文本，不强制包装为 JSON。

### R3. 参数与注册表校验

调用 handler 前，根据注入的工具 schema 检查工具名称、输入对象、必填字段、未知字段、基础 JSON 类型、数组 item 和 enum。schema 不存在返回 `unknown_tool`；schema 存在但 handler 不存在返回 `handler_missing`。两者及其他校验失败均不得运行 `PreToolUse` 或 handler。实现不得新增第三方 JSON Schema 依赖，且保留 `TOOLS`/`TOOL_HANDLERS` 双注册表和依赖注入约定。

### R4. 风险确认与 hook 行为

保留 `PreToolUse` 的注册顺序和首个 blocker 语义。deny-list 返回 `command_blocked`，用户拒绝返回 `user_rejected`，其他兼容字符串 blocker 返回 `hook_blocked`；内置 blocker 和字符串 blocker 默认不可重试，自定义 `HookBlock` 可通过显式 `retryable=True` 请求一次语义重试。`PostToolUse` 只在 handler 实际返回后运行；为兼容现有行为，其非 `None` 返回值仍由循环忽略，而异常转换为 `post_hook_error`。未执行调用仍必须完成结构化结果和审计记录。

### R5. 任意失败中止同批

一个模型响应包含多个工具调用时，首个失败立即中止同批剩余调用。剩余调用不得进入校验、hook 或 handler，并分别返回 `batch_aborted`，关联首个失败的 ID 和错误码。完整结果回填后，下一模型轮次仍可选择修正或替代方案。

### R6. 重复调用与循环预算

同一 `tool_use_id` 在一次 `agent_loop` 调用内再次出现时始终返回 `duplicate_call`。同一工具名和规范化参数仅在上一次结果 `retryable=True` 时允许一次重试；第二次尝试之后再次调用必须拒绝。未实际执行的 `batch_aborted` 调用不占用语义重试次数。

模型请求轮次默认限制为 `max_iterations=20`，调用方可以覆盖。该参数必须是正整数，且 `bool`、零、负数和其他类型在首次模型请求前以 `ValueError` 拒绝。达到上限后不再请求模型，保留已有消息历史并追加 `loop_limit` 结构化终止事件；该事件没有真实 `tool_use_id`，不得伪造 `tool_result`。

### R7. 旧式 handler 错误兼容

handler 返回值仅在以 `Error:` 开头时升级为失败。`Error: Timeout (120s)` 映射为 `code=timeout`、`retryable=True`；其他旧式错误映射为 `code=tool_error`、`retryable=False`。普通成功文本即使包含单词 `error` 也不得误判。

### R8. 可选内存审计

`agent_loop` 接受可选的调用方 `audit_log` 列表。传入时，每个实际或中止的工具调用追加一条有界记录，包含代理名、迭代、批次序号、工具名、调用 ID、已完成阶段、决策、结果码、可重试性和输出大小；任何 handler 执行前失败或 `batch_aborted` 记录的 `output_size` 为 `0`。记录不得包含完整参数、prompt、异常正文或工具输出。不传时不额外打印或持久化，返回类型仍是原消息列表。

### R9. 调用方兼容

`main.py` 继续复用可变历史，`subagent.py` 继续复用同一循环并排除 `subagent` 工具。共享的 `latest_response_text(messages)` 提取正常 assistant 文本或最终 `loop_limit` user 文本事件；CLI 的可测试打印适配器显示该消息，子代理文本适配器返回该消息。

### R10. 测试

新增标准库 `unittest`，通过 fake Anthropic client 和属性式 block 覆盖成功、所有主要失败分类、任意失败批次中止、重复与一次重试、循环上限、hook 顺序、审计脱敏、主代理和子代理兼容。测试必须恢复 `config.client`、`config.SYSTEM`、`config.MODEL`、`hooks.HOOKS` 和 `hooks._SETUP_COMPLETE` 等共享状态。

## Acceptance Criteria

- [x] AC-1：成功调用依次完成校验、风险检查、handler、Post hook 和回填；成功 `content` 保持原始文本且 ID 一一对应。
- [x] AC-2：未知工具、缺失 handler、参数错误、用户拒绝、命令拦截、hook/handler 异常和旧式错误均返回 `is_error=True` 的 JSON 失败结果；消息不超过 1000 字符，handler 不在不允许的路径执行。
- [x] AC-3：同批首个失败后，所有剩余工具均不执行并各自返回关联原因的 `batch_aborted`。
- [x] AC-4：重复 ID 永久拒绝；相同工具与规范化参数只在可重试失败后允许一次重试，之后稳定返回 `duplicate_call`。
- [x] AC-5：无效 `max_iterations` 在首次模型请求前拒绝；有效运行不超过预算，超限追加可由 CLI 和子代理适配器读取的 `loop_limit` 文本事件，而不是无匹配 ID 的 `tool_result`。
- [x] AC-6：超时旧式错误可重试，其他 `Error:` 旧式错误默认不可重试，普通成功文本不误判。
- [x] AC-7：`audit_log` 包含规定的有界元数据和阶段顺序，不包含完整参数、prompt、异常正文或工具输出；省略参数时没有额外审计副作用。
- [x] AC-8：权限 hook 顺序和首个 blocker 语义保持不变，用户拒绝和 deny-list 均无需异常即可进入结果链路。
- [x] AC-9：主 CLI、受限子代理、现有技能测试和工具注册表行为保持兼容。
- [x] AC-10：`python -m unittest discover -s tests -p "test*.py" -v` 通过。

## Out Of Scope

- 异步或并行工具执行、任务队列、数据库、持久化审计或远程日志服务。
- 更换 Anthropic 客户端、模型传输重试策略或 CLI 交互模型。
- 重写全部工具为新异常体系，或引入完整第三方 JSON Schema 实现。
- 完整 shell 解析器、安全沙箱或超出现有权限 hook 的安全加固。
- 将平坦仓库迁移成新的 Python package 结构。
