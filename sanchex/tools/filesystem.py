import glob as glob_module
from pathlib import Path

from ..config import WORKDIR
from ..context.conversation import bound_tool_output


def run_read(
    path: str,
    limit: int | None = None,
    *,
    workdir: Path = WORKDIR,
) -> str:
    """Read a workspace-relative text file with an optional line limit."""
    try:
        file_path = (workdir / path).resolve()
        lines = file_path.read_text().splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit} more lines)"]
        return bound_tool_output("\n".join(lines), source="read_file")
    except Exception as exc:
        return f"Error: {exc}"


def run_write(path: str, content: str, *, workdir: Path = WORKDIR) -> str:
    """Write text to a workspace-relative path."""
    try:
        file_path = (workdir / path).resolve()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content)
        return f"Wrote {len(content)} bytes to {path}"
    except Exception as exc:
        return f"Error: {exc}"


def run_edit(
    path: str,
    old_text: str,
    new_text: str,
    *,
    workdir: Path = WORKDIR,
) -> str:
    """Replace the first exact text match in a workspace file."""
    try:
        file_path = (workdir / path).resolve()
        text = file_path.read_text()
        if old_text not in text:
            return f"Error: text not found in {path}"
        file_path.write_text(text.replace(old_text, new_text, 1))
        return f"Edited {path}"
    except Exception as exc:
        return f"Error: {exc}"


def run_glob(pattern: str, *, workdir: Path = WORKDIR) -> str:
    """Return matching paths that remain inside the workspace."""
    try:
        results = []
        for match in glob_module.glob(pattern, root_dir=workdir):
            if (workdir / match).resolve().is_relative_to(workdir):
                results.append(match)
        return (
            bound_tool_output("\n".join(results), source="glob")
            if results
            else "(no matches)"
        )
    except Exception as exc:
        return f"Error: {exc}"
