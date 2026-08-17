import os
from pathlib import Path
from typing import Iterable

from .. import config


SKILLS_DIR = config.SKILLS_DIR
SKILL_REGISTRY: dict[str, dict[str, str]] = {}
CATALOG_PREVIEW_MAX_CHARS = 4_000
CATALOG_PREVIEW_MAX_ENTRIES = 20
SKILL_DESCRIPTION_MAX_CHARS = 240
SKILL_NAME_MAX_CHARS = 128
SKILL_CHUNK_MAX_CHARS = 11_000
SKILL_LIST_DEFAULT_LIMIT = 20
SKILL_LIST_MAX_LIMIT = 30
DIAGNOSTIC_MAX_CHARS = 500
DIAGNOSTIC_MAX_ENTRIES = 50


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
    except StopIteration as exc:
        raise ValueError("unterminated skill frontmatter") from exc

    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition(":")
        key = key.strip()
        if not separator or not key or key in meta:
            raise ValueError("invalid skill frontmatter")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        meta[key] = value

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


def _bounded(value: object, limit: int) -> str:
    text = str(value).replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..."


def _append_diagnostic(diagnostics: list[str], message: object) -> None:
    if diagnostics and diagnostics[-1] == "Additional skill diagnostics were omitted":
        return
    if len(diagnostics) < DIAGNOSTIC_MAX_ENTRIES - 1:
        diagnostics.append(_bounded(message, DIAGNOSTIC_MAX_CHARS))
        return
    diagnostics.append("Additional skill diagnostics were omitted")


def _default_skill_roots() -> tuple[Path, ...]:
    roots = list(config.skill_roots())
    if SKILLS_DIR != config.SKILLS_DIR:
        replacement = SKILLS_DIR.resolve()
        roots = [replacement, *roots[1:]] if roots else [replacement]
    return tuple(roots)


def _normalize_roots(
    skills_dirs: Path | Iterable[Path] | None,
) -> tuple[Path, ...]:
    if skills_dirs is None:
        candidates = _default_skill_roots()
    elif isinstance(skills_dirs, Path):
        candidates = (skills_dirs,)
    else:
        candidates = tuple(skills_dirs)

    roots: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        root = Path(candidate).resolve()
        key = str(root).casefold() if os.name == "nt" else str(root)
        if key in seen:
            continue
        seen.add(key)
        roots.append(root)
    return tuple(roots)


def _scan_skills(
    skills_dirs: Path | Iterable[Path] | None = None,
) -> tuple[str, ...]:
    """在应用设置阶段发现技能清单，并隔离单项失败。"""
    SKILL_REGISTRY.clear()
    diagnostics: list[str] = []
    for root in _normalize_roots(skills_dirs):
        if not root.is_dir():
            continue

        try:
            directories = sorted(root.iterdir(), key=lambda path: path.name.casefold())
        except OSError:
            _append_diagnostic(diagnostics,
                f"Skill root '{root.name}' could not be scanned",
            )
            continue

        for directory in directories:
            if not directory.is_dir():
                continue
            manifest = directory / "SKILL.md"
            if not manifest.is_file():
                continue

            try:
                raw = manifest.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                _append_diagnostic(diagnostics,
                    f"Skill '{directory.name}' could not be read and was skipped",
                )
                continue

            try:
                meta, body = _parse_frontmatter(raw)
            except ValueError:
                _append_diagnostic(
                    diagnostics,
                    f"Skill '{directory.name}' has invalid frontmatter and was skipped",
                )
                continue
            name = meta.get("name", directory.name).strip() or directory.name
            if (
                len(name) > SKILL_NAME_MAX_CHARS
                or any(ord(character) < 32 or ord(character) == 127 for character in name)
            ):
                _append_diagnostic(diagnostics,
                    f"Skill in '{directory.name}' has an invalid name and was skipped",
                )
                continue
            if name in SKILL_REGISTRY:
                _append_diagnostic(diagnostics,
                    f"Duplicate skill '{name}' was skipped; the first discovered entry wins",
                )
                continue

            description = _bounded(
                _manifest_description(meta, body, directory.name),
                SKILL_DESCRIPTION_MAX_CHARS,
            )
            SKILL_REGISTRY[name] = {
                "name": name,
                "description": description,
                "content": raw,
                "source": f"{root.name}/{directory.name}/SKILL.md",
            }
    return tuple(diagnostics)


def _validate_page(query: object, offset: object, limit: object) -> str | None:
    if not isinstance(query, str):
        return "Error: query must be a string"
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        return "Error: offset must be a non-negative integer"
    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit <= 0
        or limit > SKILL_LIST_MAX_LIMIT
    ):
        return f"Error: limit must be between 1 and {SKILL_LIST_MAX_LIMIT}"
    return None


def list_skills(
    query: str = "",
    offset: int = 0,
    limit: int = SKILL_LIST_DEFAULT_LIMIT,
) -> str:
    """搜索并分页格式化技能元数据，不返回技能正文。"""
    error = _validate_page(query, offset, limit)
    if error:
        return error

    normalized = query.strip().casefold()
    matches = [
        skill for skill in SKILL_REGISTRY.values()
        if not normalized
        or normalized in skill["name"].casefold()
        or normalized in skill["description"].casefold()
    ]
    page = matches[offset:offset + limit]
    if not page:
        return "- (none found)"

    lines = [
        f"- **{_bounded(skill['name'], SKILL_NAME_MAX_CHARS)}**: "
        f"{_bounded(skill['description'], SKILL_DESCRIPTION_MAX_CHARS)}"
        for skill in page
    ]
    next_offset = offset + len(page)
    if next_offset < len(matches):
        lines.append(
            f"... ({len(matches) - next_offset} more; next_offset={next_offset})"
        )
    return "\n".join(lines)


def _catalog_preview() -> str:
    lines: list[str] = []
    used = 0
    for skill in list(SKILL_REGISTRY.values())[:CATALOG_PREVIEW_MAX_ENTRIES]:
        line = f"- **{skill['name']}**: {skill['description']}"
        extra = len(line) + (1 if lines else 0)
        if used + extra > CATALOG_PREVIEW_MAX_CHARS:
            break
        lines.append(line)
        used += extra

    remaining = len(SKILL_REGISTRY) - len(lines)
    if remaining:
        marker = f"... ({remaining} more; use list_skills to search the full index)"
        while lines and used + 1 + len(marker) > CATALOG_PREVIEW_MAX_CHARS:
            removed = lines.pop()
            used -= len(removed) + (1 if lines else 0)
            remaining += 1
            marker = f"... ({remaining} more; use list_skills to search the full index)"
        if len(marker) <= CATALOG_PREVIEW_MAX_CHARS:
            lines.append(marker)
    return "\n".join(lines)


def load_skill(name: str, offset: int = 0) -> str:
    """按名称返回技能清单；较大清单通过 offset 连续读取。"""
    if not isinstance(name, str) or not name:
        return "Error: name must be a non-empty string"
    if len(name) > SKILL_NAME_MAX_CHARS:
        return f"Error: name must not exceed {SKILL_NAME_MAX_CHARS} characters"
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        return "Error: offset must be a non-negative integer"

    skill = SKILL_REGISTRY.get(name)
    if skill is not None:
        content = skill["content"]
        if offset > len(content):
            return f"Error: offset exceeds skill '{name}' length"
        if offset == 0 and len(content) <= SKILL_CHUNK_MAX_CHARS:
            return content

        end = min(len(content), offset + SKILL_CHUNK_MAX_CHARS)
        chunk = content[offset:end]
        if end < len(content):
            marker = (
                f"\n[skill continuation name={name} "
                f"next_offset={end} total_chars={len(content)}]"
            )
            if len(chunk) + len(marker) > SKILL_CHUNK_MAX_CHARS:
                chunk = chunk[:SKILL_CHUNK_MAX_CHARS - len(marker)]
                end = offset + len(chunk)
                marker = (
                    f"\n[skill continuation name={name} "
                    f"next_offset={end} total_chars={len(content)}]"
                )
            return chunk + marker
        return chunk

    names = [_bounded(item, SKILL_NAME_MAX_CHARS) for item in list(SKILL_REGISTRY)[:10]]
    available = ", ".join(names) or "none"
    if len(SKILL_REGISTRY) > len(names):
        available += f", ... ({len(SKILL_REGISTRY) - len(names)} more; use list_skills)"
    return f"Error: unknown skill '{name}'. Available skills: {available}"


def build_system() -> str:
    """使用当前工作区和技能目录构建系统提示。"""
    catalog = _catalog_preview() or "- (none discovered)"
    return (
        f"You are a coding agent at {config.WORKDIR}. "
        "Before starting any multi-step task, use todo_write to plan your steps. "
        "Update status as you go.\n"
        f"Skills available:\n{catalog}\n"
        "Use list_skills to search the full index. "
        "Use load_skill to get full details when needed. "
        f"{config.MEMORY_POLICY}"
    )


def setup_skills() -> tuple[str, ...]:
    """发现技能并刷新共享系统提示。"""
    diagnostics = _scan_skills()
    config.SYSTEM = build_system()
    return diagnostics
