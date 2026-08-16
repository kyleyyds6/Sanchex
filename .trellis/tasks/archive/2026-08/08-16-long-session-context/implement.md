# 长会话上下文管理实施计划

## 1. 实施顺序

1. 新增 `context.py`：实现 `ContextBudget`、消息交换分组、成功工具输出裁剪、确定性摘要、文件事件模型和请求视图构造；先用纯函数测试预算边界。
2. 新增 `session_store.py`：实现 session key 清洗、版本校验、缺失/损坏/未知版本回退、字段/数量上限和同目录临时文件原子替换。
3. 修改 `tools.py`：接入统一成功输出上限，覆盖 `bash`、`read_file`、`glob`，保持既有错误和空结果文本；不改变权限 hook 或工具 schema。
4. 修改 `agent.py`：为 `agent_loop`/`_agent_loop`/执行状态增加可选上下文依赖；请求前使用副本视图，成功/失败工具路径记录文件事件，保持原始消息追加和 audit/failure envelope。
5. 修改 `main.py`：建立 session 生命周期，读取 `SANCHEX_SESSION_ID`，加载/保存上下文，处理退出和存档诊断；未设置 ID 时使用新 session。
6. 新增并补充测试：上下文预算与摘要、工具输出边界、session 存档、agent 请求副本、CLI 恢复/隔离、全局状态恢复和子代理默认隔离。
7. 运行全量 unittest，复核 diff 和敏感信息边界；若发现规范缺口，再更新对应 `.trellis/spec/backend` 文档。

## 2. 验证命令

```text
python -m unittest discover -s tests -p "test*.py" -v
python -m compileall agent.py context.py session_store.py tools.py main.py subagent.py tests
git diff --check
git status --short
```

不报告仓库未配置的 lint、formatter、type-check、coverage 或 pytest 结果。

## 3. 风险文件与检查点

- `agent.py`：请求消息形状、tool-use/tool-result 配对、Stop hook 和失败 envelope 是最高风险；每次改动后先跑 `tests/test_agent.py`。
- `tools.py`：成功输出上限可能影响已有调用者；保留 `Error:`、`(no output)`、`(no matches)` 并补直接 handler 边界测试。
- `main.py`：session ID 和保存失败不能阻塞交互；用临时目录测试，不写真实 `.trellis/.runtime`。
- `session_store.py`：原子替换、路径清洗和坏档回退必须在 Windows 环境下验证。
- 全局状态：测试 `tearDown` 恢复 `config`、hooks、skills registry 和 todos，避免顺序污染。

## 4. 回滚点

1. 若请求协议回归，暂时让 `agent_loop(context=None)` 走原始 `messages` 路径，保留新模块和单元测试。
2. 若工具输出兼容性回归，恢复 handler 的旧硬上限，同时保留请求视图层的二次预算裁剪。
3. 若存档写入失败，只禁用保存并继续新 session；不得读取或发送不完整临时文件。
