"""What accounts exist right now.

The directory itself is the record: there is no separate database that
could drift out of step with it. An account belongs to this tool when its
comment ends with the employee ID in brackets, "Grace Wanjiru [E1001]".
Everything else (admins, service accounts) is left alone.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

MANAGED = re.compile(r"^(?P<name>.*?)\s*\[(?P<id>[A-Za-z0-9-]{1,20})\]$")
EPOCH = date(1970, 1, 1)


class StateError(RuntimeError):
    pass


@dataclass
class Account:
    username: str
    employee_id: str | None
    display_name: str
    groups: set[str] = field(default_factory=set)
    enabled: bool = True
    disabled_on: date | None = None
    home: str | None = None

    @property
    def managed(self) -> bool:
        return self.employee_id is not None


@dataclass
class Directory:
    kind: str  # "linux" or "ad"
    accounts: dict[str, Account]
    groups: set[str]

    def by_employee(self) -> dict[str, Account]:
        return {a.employee_id.upper(): a for a in self.accounts.values() if a.employee_id}


def comment_for(display_name: str, employee_id: str) -> str:
    return f"{display_name} [{employee_id}]"


def split_comment(comment: str) -> tuple[str, str | None]:
    m = MANAGED.match(comment.split(",")[0].strip())
    if m:
        return m.group("name"), m.group("id")
    return comment.split(",")[0], None


# --- Linux ----------------------------------------------------------------------

def parse_linux(passwd: str, group: str, shadow: str, today: date) -> Directory:
    members: dict[str, set[str]] = {}
    groups: set[str] = set()
    for line in group.splitlines():
        parts = line.split(":")
        if len(parts) < 4:
            continue
        groups.add(parts[0])
        for user in filter(None, parts[3].split(",")):
            members.setdefault(user, set()).add(parts[0])

    shadow_info: dict[str, tuple[str, str]] = {}
    for line in shadow.splitlines():
        parts = line.split(":")
        if len(parts) >= 8:
            shadow_info[parts[0]] = (parts[1], parts[7])

    accounts: dict[str, Account] = {}
    for line in passwd.splitlines():
        parts = line.split(":")
        if len(parts) < 7:
            continue
        username, comment, home = parts[0], parts[4], parts[5]
        display, emp_id = split_comment(comment)
        pw, expire = shadow_info.get(username, ("", ""))
        locked = pw.startswith("!")
        expires_on = EPOCH + timedelta(days=int(expire)) if expire.strip().isdigit() else None
        expired = expires_on is not None and expires_on <= today
        accounts[username] = Account(
            username=username, employee_id=emp_id, display_name=display,
            groups=members.get(username, set()), enabled=not (locked or expired),
            disabled_on=expires_on if expired else None, home=home,
        )
    return Directory("linux", accounts, groups)


def read_linux(today: date, root: str = "/") -> Directory:
    def read(name: str) -> str:
        with open(os.path.join(root, "etc", name), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    try:
        shadow = read("shadow")
    except PermissionError:
        raise StateError("reading /etc/shadow needs root; run with sudo") from None
    return parse_linux(read("passwd"), read("group"), shadow, today)


# --- exported directory (Active Directory) ---------------------------------------

def read_json(path: str) -> Directory:
    """State exported by ad/Export-DirectoryState.ps1 (or written by hand)."""
    with open(path, encoding="utf-8-sig") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as exc:
            raise StateError(f"{path}: not valid JSON ({exc})") from None
    if not isinstance(data, dict) or "accounts" not in data:
        raise StateError(f"{path}: expected an object with 'accounts'")
    accounts = {}
    for raw in data["accounts"] or []:
        username = raw.get("username")
        if not username:
            raise StateError(f"{path}: an account has no username")
        disabled_on = raw.get("disabled_on")
        groups = raw.get("groups") or []
        accounts[username] = Account(
            username=username,
            employee_id=raw.get("employee_id") or None,
            display_name=raw.get("display_name") or username,
            groups=set([groups] if isinstance(groups, str) else groups),
            enabled=bool(raw.get("enabled", True)),
            disabled_on=date.fromisoformat(disabled_on[:10]) if disabled_on else None,
        )
    groups = data.get("groups") or []
    return Directory(data.get("kind", "ad"), accounts, set([groups] if isinstance(groups, str) else groups))
