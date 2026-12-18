"""Append-only audit log: one JSON line per step that was run.

It records who ran the change, what was done to which account and whether
it worked. It never records a password.
"""

from __future__ import annotations

import getpass
import json
import os
from datetime import datetime, timezone


def actor() -> str:
    for var in ("SUDO_USER", "USER", "USERNAME"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


class AuditLog:
    def __init__(self, path: str):
        self.path = path
        self.who = actor()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        self.fh = os.fdopen(fd, "a", encoding="utf-8")

    def record(self, action, step: str, ok: bool, error: str = "") -> None:
        entry = {
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "by": self.who,
            "change": action.kind,
            "user": action.username or None,
            "employee_id": action.employee_id,
            "step": step,
            "ok": ok,
        }
        if error:
            entry["error"] = error
        self.fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.fh.flush()

    def close(self) -> None:
        self.fh.close()


def write_credentials(path: str, passwords: dict[str, str], names: dict[str, str]) -> None:
    """Temporary passwords, readable by the owner only."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("username,name,temporary_password\n")
        for user, pw in sorted(passwords.items()):
            fh.write(f"{user},{names.get(user, '')},{pw}\n")
