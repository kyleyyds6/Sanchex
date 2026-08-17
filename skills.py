from pathlib import Path

import config


SKILLS_DIR = config.SKILLS_DIR
SKILL_REGISTRY: dict[str, dict[str, str]] = {}


def _parse_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    """解析技能清单使用的扁平 YAML 字段。

    技能发现只需要标量元数据，因此保持解析器精简，
    以避免给代理运行时增加 YAML 依赖。
    """
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw

    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        return {}, raw

    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if not separator:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        meta[key.strip()] = value

    return meta, "\n".join(lines[end + 1:])


def _manifest_description(meta: dict[str, str], body: str, directory_name: str) -> str:
    """按元数据、标题或目录名的优先级选择技能描述。"""
    description = meta.get("description", "").strip()
    if description:
        return description

    for line in body.splitlines():
        if line.lstrip().startswith("#"):
            heading = line.lstrip("# ").strip()
            if heading:
                return heading
    return directory_name


def _scan_skills(skills_dir: Path | None = None) -> None:
    """在应用设置阶段发现技能清单。"""
    root = skills_dir or SKILLS_DIR
    SKILL_REGISTRY.clear()
    if not root.is_dir():
        return

    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        manifest = directory / "SKILL.md"
        if not manifest.is_file():
            continue

        raw = manifest.read_text(encoding="utf-8")
        meta, body = _parse_frontmatter(raw)
        name = meta.get("name", directory.name).strip() or directory.name
        description = _manifest_description(meta, body, directory.name)
        SKILL_REGISTRY[name] = {
            "name": name,
            "description": description,
            "content": raw,
        }


def list_skills() -> str:
    """将已发现的技能格式化为供系统提示使用的紧凑目录。"""
    return "\n".join(
        f"- **{skill['name']}**: {skill['description']}"
        for skill in SKILL_REGISTRY.values()
    )


def load_skill(name: str) -> str:
    """返回技能清单；名称未知时返回可直接处理的错误信息。"""
    skill = SKILL_REGISTRY.get(name)
    if skill is not None:
        return skill["content"]

    available = ", ".join(SKILL_REGISTRY) or "none"
    return f"Error: unknown skill '{name}'. Available skills: {available}"


def build_system() -> str:
    """使用当前工作区和技能目录构建系统提示。"""
    catalog = list_skills() or "- (none discovered)"
    return (
        f"You are a coding agent at {config.WORKDIR}. "
        "Before starting any multi-step task, use todo_write to plan your steps. "
        "Update status as you go.\n"
        f"Skills available:\n{catalog}\n"
        "Use load_skill to get full details when needed. "
        f"{config.MEMORY_POLICY}"
    )


def setup_skills() -> None:
    """发现技能并刷新共享系统提示。"""
    _scan_skills()
    config.SYSTEM = build_system()
