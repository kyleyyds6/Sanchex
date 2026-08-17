import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..context.conversation import (
    DEFAULT_FILE_EVENTS,
    DEFAULT_SUMMARY_CHARS,
    MAX_EVENT_FIELD_CHARS,
    redact_sensitive_text,
)


SESSION_VERSION = 1
MAX_SESSION_FILE_BYTES = 1_000_000
_SAFE_KEY = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class SessionData:
    """会话存档中的有界摘要与文件事件。"""

    session_id: str
    summary: str = ""
    file_events: list[dict[str, object]] = field(default_factory=list)


class SessionStore:
    """在单独的运行态目录中原子读写版本化会话 JSON。"""

    def __init__(
        self,
        root: Path,
        *,
        max_summary_chars: int = DEFAULT_SUMMARY_CHARS,
        max_file_events: int = DEFAULT_FILE_EVENTS,
        max_event_field_chars: int = MAX_EVENT_FIELD_CHARS,
    ) -> None:
        self.root = root.resolve()
        self.max_summary_chars = self._limit("max_summary_chars", max_summary_chars, True)
        self.max_file_events = self._limit("max_file_events", max_file_events, True)
        self.max_event_field_chars = self._limit(
            "max_event_field_chars", max_event_field_chars, False
        )

    @staticmethod
    def _limit(name: str, value: object, allow_zero: bool) -> int:
        minimum = 0 if allow_zero else 1
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < minimum
        ):
            qualifier = "non-negative" if allow_zero else "positive"
            raise ValueError(f"{name} must be a {qualifier} integer")
        return value

    @staticmethod
    def _bounded(value: object, limit: int) -> str:
        text = str(value).replace("\x00", "").strip()
        if len(text) <= limit:
            return text
        if limit <= 3:
            return text[:limit]
        return text[:limit - 3] + "..."

    def _bounded_sensitive(self, value: object, limit: int) -> str:
        return self._bounded(redact_sensitive_text(str(value)), limit)

    def _safe_event_path(self, value: object) -> str:
        text = redact_sensitive_text(str(value)).replace("\x00", "").strip()
        if not text:
            return "<unknown>"
        try:
            path = Path(text)
            if path.is_absolute() or ".." in path.parts:
                return "<outside-workspace>"
            normalized = path.as_posix()
        except (OSError, RuntimeError, ValueError):
            return "<invalid-path>"
        return self._bounded(normalized, self.max_event_field_chars)

    def session_key(self, session_id: object) -> str:
        raw = str(session_id).strip()
        if not raw:
            raise ValueError("session_id must be a non-empty string")
        safe_label = redact_sensitive_text(raw)
        prefix = _SAFE_KEY.sub("_", safe_label).strip("._-")[:80] or "session"
        digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:12]
        return f"{prefix}-{digest}"

    def path_for(self, session_id: object) -> Path:
        path = self.root / f"{self.session_key(session_id)}.json"
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError("session path must stay inside the store root")
        return resolved

    def _empty(self, session_id: str) -> SessionData:
        return SessionData(session_id=session_id)

    def _normalize_summary(self, value: object) -> str:
        if not isinstance(value, str) or self.max_summary_chars == 0:
            return ""
        text = redact_sensitive_text(value)
        if len(text) <= self.max_summary_chars:
            return text
        marker = "[earlier context omitted]\n"
        if len(marker) >= self.max_summary_chars:
            return text[-self.max_summary_chars:]
        return marker + text[-(self.max_summary_chars - len(marker)):]

    def _normalize_events(
        self,
        value: object,
    ) -> list[dict[str, object]]:
        if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
            return []
        events = []
        candidates = list(value)[-self.max_file_events:] if self.max_file_events else []
        for item in candidates:
            if not isinstance(item, Mapping):
                continue
            seq = item.get("seq", 0)
            output_size = item.get("output_size", 0)
            events.append({
                "seq": seq if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0 else 0,
                "op": self._bounded_sensitive(item.get("op", "unknown"), 16),
                "path": self._safe_event_path(item.get("path", "<unknown>")),
                "detail": self._bounded_sensitive(
                    item.get("detail", ""),
                    self.max_event_field_chars,
                ),
                "status": self._bounded_sensitive(item.get("status", "unknown"), 64),
                "output_size": output_size
                if isinstance(output_size, int)
                and not isinstance(output_size, bool)
                and output_size >= 0
                else 0,
            })
        return events

    def load(self, session_id: str) -> tuple[SessionData, str | None]:
        """加载会话；坏档返回空状态和有界诊断。"""
        path = self.path_for(session_id)
        try:
            if not path.exists():
                return self._empty(session_id), None
            if path.stat().st_size > MAX_SESSION_FILE_BYTES:
                return self._empty(session_id), "Session data is too large; starting with empty context"
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return self._empty(session_id), None
        except (OSError, UnicodeError, json.JSONDecodeError):
            return self._empty(session_id), "Session data is unreadable; starting with empty context"

        if not isinstance(payload, Mapping):
            return self._empty(session_id), "Session data is invalid; starting with empty context"
        if payload.get("version") != SESSION_VERSION:
            return self._empty(session_id), "Session version is unsupported; starting with empty context"
        if payload.get("session_key") != self.session_key(session_id):
            return self._empty(session_id), "Session identity does not match; starting with empty context"

        return SessionData(
            session_id=session_id,
            summary=self._normalize_summary(payload.get("summary", "")),
            file_events=self._normalize_events(payload.get("file_events", [])),
        ), None

    def save(self, data: SessionData) -> str | None:
        """原子保存会话；失败时清理临时文件并返回诊断。"""
        path = self.path_for(data.session_id)
        payload = {
            "version": SESSION_VERSION,
            "session_key": self.session_key(data.session_id),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "summary": self._normalize_summary(data.summary),
            "file_events": self._normalize_events(data.file_events),
        }
        temporary_path: Path | None = None
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.root,
                prefix=f".{payload['session_key']}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(
                    payload,
                    temporary,
                    ensure_ascii=True,
                    indent=2,
                    sort_keys=True,
                )
                temporary.write("\n")
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, path)
        except (OSError, TypeError, ValueError):
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return "Session data could not be saved"
        return None
