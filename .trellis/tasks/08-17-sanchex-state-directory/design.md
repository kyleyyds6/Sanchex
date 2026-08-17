# 技术设计：可配置 Sanchex 运行目录

## 边界

Sanchex 的配置层负责解析 `SANCHEX_HOME`；CLI 会话层负责选择新目录或读取旧
目录；`SessionStore` 继续负责单个目录内的路径约束、序列化和原子写入。Trellis
脚本和 active-task schema 不修改。

## 配置契约

```text
SANCHEX_HOME 未设置  -> <cwd>/.sanchex
SANCHEX_HOME=relative -> <cwd>/<relative>
SANCHEX_HOME=absolute -> <absolute>
会话目录             -> <sanchex-home>/runtime/sessions
```

`config.py` 保留现有 `load_dotenv(override=True)` 行为，新增一个可测试的路径解析
函数，统一执行 `strip()`、`expanduser()` 和相对路径解析。`WORKDIR` 作为本次进程
的当前工作目录快照，避免运行中 `chdir` 造成会话目录漂移。

## 读取与迁移数据流

```text
_open_session
  -> new_store = <SANCHEX_HOME>/runtime/sessions
  -> 若新文件存在：只从 new_store.load(session_id)
  -> 若新文件不存在且旧文件存在：从 legacy_store.load(session_id)
  -> _save_session 始终写 new_store
```

旧目录固定为 `<cwd>/.trellis/.runtime/sessions`，只作为兼容读取源。新目录存在
损坏或版本不兼容文件时，保留新目录的诊断结果，不回退旧文件，避免旧状态覆盖
用户已经开始使用的新状态。旧文件不删除；迁移通过下一次正常保存完成。

## 测试与回滚

- 单元测试覆盖默认、相对、绝对路径和新/旧目录优先级。
- CLI 会话测试验证旧状态被恢复后保存到新目录。
- `.env.example` 只包含占位值。
- 若迁移出现问题，可暂时取消 `SANCHEX_HOME`，恢复默认新目录；旧文件仍在，
  不需要破坏性回滚。

## 风险

- 相对路径若按进程启动目录而非仓库目录解析，会造成状态分散；设计固定使用
  `config.WORKDIR`。
- 兼容读取必须区分“新文件不存在”和“新文件损坏”；通过先检查
  `new_store.path_for(session_id).is_file()` 保证优先级明确。
