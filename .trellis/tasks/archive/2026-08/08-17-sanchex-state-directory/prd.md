# 可配置 Sanchex 运行目录

## Goal

让 Sanchex 的长会话状态脱离 `.trellis/`，避免与 Trellis 运行态共享目录；同时允许用户通过 `.env` 自定义 `.sanchex` 根目录。

## Background and Confirmed Facts

- 当前 `main._open_session()` 在 `main.py:40` 固定使用
  `.trellis/.runtime/sessions/`。
- `config.py` 已在导入时调用 `load_dotenv(override=True)`，因此项目根目录的
  `.env` 可以提供新的配置项。
- `.trellis/.runtime/sessions/` 同时被 Trellis 的 active-task 逻辑扫描；该逻辑在
  `active_task.py:599-618` 只接受恰好一个 JSON 文件作为无上下文 key 时的兜底。
- 当前工作区 `main.py` 另有一处用户未提交的提示符修改；本任务不改变或覆盖该修改。

## Requirements

### R1. 默认目录

未配置环境变量时，Sanchex 会话根目录必须是当前工作目录下的
`.sanchex`，会话文件继续位于 `runtime/sessions/` 子目录：

```text
<cwd>/.sanchex/runtime/sessions/
```

### R2. 环境变量覆盖

使用 `SANCHEX_HOME` 指定 `.sanchex` 根目录。绝对路径直接使用；相对路径相对
当前工作目录解析。`SANCHEX_HOME` 由现有 `.env` 加载机制提供，也支持进程环境变量。

### R3. 旧会话兼容

当新目录中不存在当前 session 的文件，而旧目录中存在有效文件时，启动时读取旧
文件；本轮退出或回合保存时写入新目录。旧文件不自动删除。

当新目录已有文件但文件损坏或版本不兼容时，不得用旧目录静默覆盖新目录的状态。

### R4. 安全与边界

- 会话路径必须保持在配置的 Sanchex 根目录内。
- 不把完整历史、提示词、文件正文或 shell 输出写入持久化文件。
- `.trellis/` 下的 Trellis workflow、task、spec、workspace 和 Trellis runtime 行为
  不得改变。

### R5. 文档和测试

- 提供不含密钥的 `.env.example`，说明 `SANCHEX_HOME` 和默认值。
- 更新后端上下文管理与运行架构规范。
- 增加默认路径、绝对/相对覆盖、旧目录恢复和新目录保存的回归测试。

## Acceptance Criteria

- [x] 空配置启动后，新会话文件出现在 `<cwd>/.sanchex/runtime/sessions/`，而不是 `.trellis/`。
- [x] `SANCHEX_HOME` 为绝对路径时，文件写入指定目录。
- [x] `SANCHEX_HOME` 为相对路径时，文件写入 `<cwd>/<value>/runtime/sessions/`。
- [x] 固定 `SANCHEX_SESSION_ID` 时，旧 `.trellis/.runtime/sessions/` 文件能被读取并迁移写入新目录。
- [x] 新目录存在损坏文件时，不会回退到旧目录覆盖它。
- [x] 现有会话管理、上下文裁剪和文件事件测试全部通过。
- [x] `.env.example` 不含真实凭据，且文档明确 `.trellis/` 仅由 Trellis 使用。

## Out of Scope

- 不删除或批量搬迁用户已有的旧会话文件。
- 不修改 Trellis CLI、`.trellis/scripts/` 或 Trellis 的 active-task schema。
- 不改变 session id 的生成、摘要算法或文件事件字段。

## Open Questions

无。环境变量名采用 `SANCHEX_HOME`，默认值和迁移策略已由用户确认。
