import json
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


DEFAULT_CONNECT_TIMEOUT_SECONDS = 10.0
DEFAULT_TOOL_TIMEOUT_SECONDS = 60.0
MAX_TIMEOUT_SECONDS = 300.0
MAX_CONFIG_CHARS = 256_000
MAX_SERVERS = 16
MAX_DIAGNOSTIC_CHARS = 1_000
_SERVER_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class MCPServerConfig:
    server_id: str
    transport: str
    command: str | None = None
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    cwd: Path | None = None
    url: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS
    tool_timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS


def _bound(value: object, limit: int = MAX_DIAGNOSTIC_CHARS) -> str:
    text = str(value).replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..."


def _expand_environment(value: str) -> str:
    missing: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        resolved = os.getenv(name)
        if resolved is None:
            missing.add(name)
            return ""
        return resolved

    expanded = _ENV_REFERENCE.sub(replace, value)
    if missing:
        raise ConfigError("missing_environment")
    return expanded


def _string_map(value: object, field: str) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise ConfigError(f"invalid_{field}")
    result: list[tuple[str, str]] = []
    for key, item in value.items():
        if not isinstance(key, str) or not key or not isinstance(item, str):
            raise ConfigError(f"invalid_{field}")
        result.append((key, _expand_environment(item)))
    return tuple(result)


def _timeout(value: object, field: str, default: float) -> float:
    if value is None:
        return default
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
        or value <= 0
        or value > MAX_TIMEOUT_SECONDS
    ):
        raise ConfigError(f"invalid_{field}")
    return float(value)


def parse_server(
    server_id: object,
    raw: object,
    workdir: Path,
) -> MCPServerConfig:
    if not isinstance(server_id, str) or not _SERVER_ID.fullmatch(server_id):
        raise ConfigError("invalid_server_id")
    if not isinstance(raw, Mapping):
        raise ConfigError("invalid_server_entry")

    transport = raw.get("transport")
    has_command = "command" in raw
    has_url = "url" in raw
    if transport is None:
        if has_command == has_url:
            raise ConfigError("ambiguous_transport")
        transport = "stdio" if has_command else "streamable-http"
    if transport not in ("stdio", "streamable-http"):
        raise ConfigError("unsupported_transport")

    common_fields = {"transport", "connectTimeoutSeconds", "toolTimeoutSeconds"}
    if transport == "stdio":
        allowed = common_fields | {"command", "args", "env", "cwd"}
        if set(raw) - allowed or has_url:
            raise ConfigError("invalid_stdio_fields")
        command = raw.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ConfigError("invalid_command")
        command = _expand_environment(command).strip()
        if not command:
            raise ConfigError("invalid_command")
        args = raw.get("args", [])
        if not isinstance(args, list) or any(not isinstance(item, str) for item in args):
            raise ConfigError("invalid_args")
        args = [_expand_environment(item) for item in args]
        cwd_value = raw.get("cwd")
        if cwd_value is not None and not isinstance(cwd_value, str):
            raise ConfigError("invalid_cwd")
        cwd = None
        if isinstance(cwd_value, str) and cwd_value.strip():
            try:
                cwd_value = _expand_environment(cwd_value)
                cwd = Path(cwd_value).expanduser()
                if not cwd.is_absolute():
                    cwd = workdir / cwd
                cwd = cwd.resolve()
            except (OSError, RuntimeError) as exc:
                raise ConfigError("invalid_cwd") from exc
        return MCPServerConfig(
            server_id=server_id,
            transport=transport,
            command=command,
            args=tuple(args),
            env=_string_map(raw.get("env"), "env"),
            cwd=cwd,
            connect_timeout_seconds=_timeout(
                raw.get("connectTimeoutSeconds"),
                "connect_timeout",
                DEFAULT_CONNECT_TIMEOUT_SECONDS,
            ),
            tool_timeout_seconds=_timeout(
                raw.get("toolTimeoutSeconds"),
                "tool_timeout",
                DEFAULT_TOOL_TIMEOUT_SECONDS,
            ),
        )

    allowed = common_fields | {"url", "headers"}
    if set(raw) - allowed or has_command:
        raise ConfigError("invalid_http_fields")
    url = raw.get("url")
    if not isinstance(url, str):
        raise ConfigError("invalid_url")
    url = _expand_environment(url)
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise ConfigError("invalid_url") from exc
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ConfigError("invalid_url")
    return MCPServerConfig(
        server_id=server_id,
        transport=transport,
        url=url,
        headers=_string_map(raw.get("headers"), "headers"),
        connect_timeout_seconds=_timeout(
            raw.get("connectTimeoutSeconds"),
            "connect_timeout",
            DEFAULT_CONNECT_TIMEOUT_SECONDS,
        ),
        tool_timeout_seconds=_timeout(
            raw.get("toolTimeoutSeconds"),
            "tool_timeout",
            DEFAULT_TOOL_TIMEOUT_SECONDS,
        ),
    )


def load_server_configs(
    path: Path,
    workdir: Path,
) -> tuple[tuple[MCPServerConfig, ...], tuple[str, ...]]:
    if not path.is_file():
        return (), ()
    try:
        raw_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return (), ("MCP configuration could not be read; MCP is disabled",)
    if len(raw_text) > MAX_CONFIG_CHARS:
        return (), ("MCP configuration is too large; MCP is disabled",)
    try:
        payload = json.loads(raw_text)
    except (json.JSONDecodeError, RecursionError):
        return (), ("MCP configuration is invalid JSON; MCP is disabled",)
    if (
        not isinstance(payload, Mapping)
        or set(payload) != {"mcpServers"}
        or not isinstance(payload.get("mcpServers"), Mapping)
    ):
        return (), ("MCP configuration has an invalid top-level shape; MCP is disabled",)

    entries = list(payload["mcpServers"].items())
    diagnostics: list[str] = []
    if len(entries) > MAX_SERVERS:
        diagnostics.append(
            f"MCP configuration exceeds {MAX_SERVERS} servers; later entries were skipped"
        )
        entries = entries[:MAX_SERVERS]

    servers: list[MCPServerConfig] = []
    for server_id, raw in entries:
        safe_id = (
            server_id
            if isinstance(server_id, str) and _SERVER_ID.fullmatch(server_id)
            else "<invalid>"
        )
        try:
            servers.append(parse_server(server_id, raw, workdir))
        except ConfigError as exc:
            diagnostics.append(_bound(
                f"MCP server '{safe_id}' is invalid ({exc}) and was skipped"
            ))
    return tuple(servers), tuple(diagnostics)
