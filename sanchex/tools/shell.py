import subprocess
from pathlib import Path

from ..config import WORKDIR
from ..context.conversation import bound_tool_output


def run_bash(command: str, *, workdir: Path = WORKDIR) -> str:
    """Run a shell command in the workspace and return bounded merged output."""
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = (result.stdout + result.stderr).strip()
        return bound_tool_output(output, source="bash") if output else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Timeout (120s)"
