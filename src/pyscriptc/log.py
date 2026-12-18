"""Structured audit logging: a tiny structlog-shaped JSON-lines layer.

Zero-dependency by design (self-host + PyPI slimness). `get_logger()` returns
a logger with `.debug/.info/.warning/.error(event, **kv)` writing one JSON
record per line to `~/.cache/pyscriptc/log/YYYYMMDD.jsonl` (or
`$PYSC_LOG_DIR/YYYYMMDD.jsonl`). Records carry `ts`, `level`, `event`,
`pysc`, `py`, `pid` plus the caller's key-values.

Level is INFO by default; DEBUG when `PYSC_DEBUG=1` or the CLI `-v` flag
flag. Files rotate by day and are capped near 10 MiB: on overflow the
oldest lines are dropped. Paths are fine to log; never log source
contents. Writes never raise — logging must not break a compile.
"""

from __future__ import annotations

import datetime
import json
import os
import platform
import sys
from pathlib import Path
from typing import Any

from pyscriptc import __version__
from pyscriptc.tacc import tacc, tget

_LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40}
_MAX_BYTES = 10 * 1024 * 1024
_debug = tget(os.environ, "PYSC_DEBUG") == "1"


def enable_debug() -> None:
    """Turn on DEBUG records for this process (the CLI `--debug` flag)."""
    global _debug
    _debug = True


def log_dir() -> Path:
    override = tget(os.environ, "PYSC_LOG_DIR")
    return Path(override) if override else Path.home() / ".cache" / "pyscriptc" / "log"


def log_path(now: datetime.date | None = None) -> Path:
    date_val = now if now is not None else datetime.date.today()
    day: str = date_val.strftime("%Y%m%d")
    return log_dir() / f"{day}.jsonl"


def _min_level() -> int:
    if _debug or tget(os.environ, "PYSC_DEBUG") == "1":
        return tacc(_LEVELS, "debug")
    return tacc(_LEVELS, "info")


def _cap(path: Path) -> None:
    try:
        if path.stat().st_size <= _MAX_BYTES:
            return
        content_lines: list[str] = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        keep: list[str] = []
        size: int = 0
        target: int = _MAX_BYTES * 4 // 5
        for line in reversed(content_lines):
            size += len(line.encode("utf-8", errors="replace"))
            if size > target:
                break
            keep.append(line)
        path.write_text("".join(reversed(keep)), encoding="utf-8")
    except OSError:
        pass


def _emit(level: str, event: str, kv: dict[str, Any]) -> None:
    if _LEVELS[level] < _min_level():
        return
    record: dict[str, Any] = {
        "ts": datetime.datetime.now(datetime.UTC).isoformat(timespec="milliseconds"),
        "level": level,
        "event": event,
        "pysc": __version__,
        "py": platform.python_version(),
        "pid": os.getpid(),
        **kv,
    }
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        _cap(path)
    except (OSError, RuntimeError):
        # OSError: the log file is unwritable. RuntimeError: Path.home() cannot
        # resolve a home directory (a Windows session without USERPROFILE, a
        # stripped `env -i` environment). Logging is diagnostics and never
        # fatal: the compiler's answer does not depend on it.
        pass


class AuditLogger:
    """Structlog-shaped API: `log.info("compile.start", source=..., fences=...)`."""

    def debug(self, event: str, **kv: object) -> None:
        _emit("debug", event, kv)

    def info(self, event: str, **kv: object) -> None:
        _emit("info", event, kv)

    def warning(self, event: str, **kv: object) -> None:
        _emit("warning", event, kv)

    def error(self, event: str, **kv: object) -> None:
        _emit("error", event, kv)


def emit_event(level: str, event: str, fields: dict[str, Any]) -> None:
    """Positional-field emit for callers outside the `**kwargs` subset.

    `AuditLogger.info("event", key=value)` spells fields as keywords, which the
    self-host lowerer does not take; this is the same record through a
    plain dict argument. Levels are the `_LEVELS` names.
    """
    _emit(level, event, fields)


def get_logger() -> AuditLogger:
    return AuditLogger()


def tail(lines: int = 50, out: object = None) -> Path:
    """Print the audit-file path and its last `lines` lines. Returns the path."""
    stream = out if out is not None else sys.stdout
    path = log_path()
    print(path, file=stream)
    if not path.exists():
        print("(no records yet)", file=stream)
        return path
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        print(f"(unreadable: {exc})", file=stream)
        return path
    for line in content[-lines:]:
        print(line, file=stream)
    return path
