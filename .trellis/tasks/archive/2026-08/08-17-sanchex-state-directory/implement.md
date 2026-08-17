# 实现计划：可配置 Sanchex 运行目录

1. [x] 在 `config.py` 增加 `SANCHEX_HOME` 路径解析契约，并保持现有 dotenv 加载顺序。
2. [x] 在 `main.py` 将会话 store 切换到 Sanchex 目录；保留当前工作区已有的提示符修改，
   仅新增独立代码块。
3. [x] 为新目录不存在、旧目录存在的情况加入兼容读取；保存始终指向新目录。
4. [x] 新增 `.env.example`，并更新 `.gitignore`、上下文管理规范和运行架构规范。
5. [x] 扩展 `tests/test_main_session.py` 与配置路径测试，覆盖默认、相对、绝对和迁移场景。
6. [x] 运行 `python -m unittest discover -s tests -p "test*.py" -v`、`compileall`、
   `git diff --check`，并检查旧 `.trellis` 路径只剩兼容代码和文档说明。
7. [x] 由质量检查确认后再提交；不包含用户已有的提示符修改，除非用户另行要求。
