# 长会话上下文管理技术设计

## 1. 设计目标与边界

本设计在现有同步 ReAct 循环外增加一个可选的上下文视图层和一个会话存储层。`agent_loop` 仍由调用方传入工具 schema、handler 和完整消息列表；上下文层只为每次模型请求生成副本，不取得历史所有权，也不改变工具调用协议。

本任务不引入 tokenizer、数据库、异步任务或新的 hook 阻塞语义。运行态只写入已被忽略的 `.trellis/.runtime/sessions/`。

## 2. 模块边界

### `context.py`

纯标准库模块，负责：

- `ContextBudget`：字符预算、工具结果上限、摘要上限、文件事件上限。
- 成功工具正文的有界裁剪，保留 `Error: ...` 和空结果约定。
- 将消息拆成可安全保留的普通交换和 assistant tool-use/user tool-result 原子交换。
- 从被移除交换中生成稳定的本地摘要。
- 记录受限的文件读写事件，并构造带固定 `[session-context]` 标记的请求视图。

该模块不导入 `agent`、`tools` 或 `main`，避免循环依赖。

### `session_store.py`

只负责版本化 JSON 存档的路径清洗、加载、校验、边界裁剪和原子保存。存档结构固定为：

```json
{
  "version": 1,
  "session_id": "safe-key",
  "summary": "bounded deterministic summary",
  "file_events": [
    {"seq": 1, "op": "read", "path": "src/app.py", "range": "limit=80", "status": "ok"}
  ]
}
```

不写入完整 prompt、模型响应、文件正文、shell 输出、异常正文或凭据。保存采用同目录临时文件加 `os.replace`，损坏/缺失/未知版本返回有界诊断并创建空状态。

### `agent.py`

扩展 `agent_loop` 的可选 `context` 参数。每次调用 `messages.create` 前调用上下文对象生成 `(system, messages_view)`；传入的原始 `messages` 仍由循环原地追加 assistant/tool-result。执行状态把已完成的文件工具调用通知上下文对象，失败 envelope 和 audit contract 不变。

### `tools.py`

复用 `context.bound_tool_output` 为 `bash`、`read_file`、`glob` 的直接 handler 输出设置硬上限，保持既有 `Error: ...`、`(no output)`、`(no matches)` 文本。写入/编辑仍只返回状态字符串，事件记录由注入的上下文在 ReAct 执行边界采集。

### `main.py`

启动时读取可选 `SANCHEX_SESSION_ID`，加载 session 状态并创建上下文对象；每个用户回合调用 `agent_loop(..., context=context)`，回合结束和退出时保存。未设置 ID 时生成新的随机 session，不自动恢复其他存档。

### `subagent.py`

不继承主 CLI 的上下文对象。现有 `agent_loop` 可选参数保持默认 `None`，因此子代理仍使用隔离的内存历史；工具集合继续排除 `subagent`，不引入递归委派。

## 3. 请求视图算法

1. 计算 system 字符成本；system 原文始终传递，不在上下文层截断。
2. 扫描 `messages`，把包含 `tool_use` 的 assistant 消息及其紧邻的 `tool_result` user 消息作为一个原子交换；普通 user/assistant 消息作为普通交换。
3. 从最新向最旧选择：当前用户回合、最近完整工具交换、失败结果、写入/编辑结果和最近的读结果优先；普通旧交换最后选择。
4. 超出剩余预算的普通交换被移除，并把其稳定文本摘要追加到 session summary；工具交换不能只删除一半。
5. 将有界 summary 和最近文件事件合并为一段 `[session-context]` 文本，注入请求视图的首个 user 消息（只复制，不改原消息）。若没有 user 消息则新增一个 user 文本消息。
6. 若不可裁剪集合本身超过预算，保留协议完整性并在上下文报告中标记 `over_budget=True`；不得删除 system 或制造不完整的 tool pair。

字符预算默认值集中在 `ContextBudget`，不依赖模型或第三方 tokenizer。所有摘要、路径和事件字段再次经过长度边界处理。

## 4. 工具输出和文件事件

- 成功正文先在工具 handler 边界经过来源标记的裁剪，再进入 `tool_result.content`；失败 JSON 不经过成功正文裁剪。
- 截断标记包含来源和省略数量，例如 `[truncated source=read_file omitted=1234 chars]`，便于摘要层识别而不伪造原文。
- `read_file` 事件保存规范化相对路径、`limit`/范围、状态和输出长度；`write_file`/`edit_file` 只保存路径、操作、状态和输入长度。
- 越界或无法规范化的路径只记录受限占位符，不把绝对路径或 `..` 原样写入存档。

## 5. 兼容性与失败处理

- 现有 `agent_loop` 调用不传 `context` 时行为保持原样，现有 fake-client 测试无需改变请求协议。
- `system`、`model`、`max_tokens`、`max_iterations` 和 hook 顺序保持不变。
- 上下文存档读写失败不会让新会话崩溃；返回诊断到内存状态，禁止把存档正文/异常全文送给模型或终端。
- 原始历史仍可供 `latest_response_text`、Stop hook 和调用方检查；只有请求副本被裁剪。

## 6. 验证与回滚

新增 `tests/test_context.py` 和 `tests/test_session_store.py`，并在 `tests/test_agent.py`/工具测试中覆盖注入和成功工具输出边界。任何协议回归时可先移除 `agent_loop` 的 `context` 参数传递，恢复原始请求路径；存档目录是独立运行态，不需要数据迁移以外的回滚操作。
