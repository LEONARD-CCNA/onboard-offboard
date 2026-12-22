"""Applies a plan to a Linux machine's local accounts.

Every change is a normal command (useradd, gpasswd, chage, tar ...) run
without a shell, so names can't be used to inject commands. Each step is
written to the audit log; passwords never are.
"""

from __future__ import annotations

import os
import re
import secrets
import string
import subprocess
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from .planner import Action, Plan
from .policy import Policy
from .state import comment_for

ALPHABET = "".join(c for c in string.ascii_letters + string.digits if c not in "Il1O0o") + "#%+=@"


def temp_password(length: int = 16) -> str:
    while True:
        pw = "".join(secrets.choice(ALPHABET) for _ in range(length))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw) and any(c in "#%+=@" for c in pw)):
            return pw


@dataclass
class Step:
    describe: str
    argv: list[str] | None = None
    stdin: str | None = None          # never logged
    check: Callable[[], str | None] | None = None  # returns an error message or None
    may_fail: bool = False


@dataclass
class Steps:
    action: Action
    steps: list[Step] = field(default_factory=list)
    password: str | None = None


def archive_path(policy: Policy, username: str, today: date) -> str:
    return os.path.join(policy.archive_dir, f"{username}-{today:%Y%m%d}.tar.gz")


def has_archive(policy: Policy, username: str, since: date | None = None) -> bool:
    """Is there an archive of this person's home, made when their account was disabled or later?

    The name has to match exactly: "jane-doe-20260101.tar.gz" is jane-doe's, not jane's. And an archive from an
    earlier departure doesn't cover what someone has done since they came back.
    """
    name = re.compile(re.escape(username) + r"-(\d{8})\.tar\.gz")
    try:
        files = os.listdir(policy.archive_dir)
    except OSError:
        return False
    earliest = f"{since:%Y%m%d}" if since else ""
    return any(m.group(1) >= earliest for f in files if (m := name.fullmatch(f)))


def steps_for(action: Action, policy: Policy, today: date, password: str | None = None) -> Steps:
    u = action.username
    out = Steps(action)
    add = out.steps.append
    if action.kind == "create_group":
        add(Step(f"create group {action.groups[0]}", ["groupadd", action.groups[0]]))
    elif action.kind == "create_user":
        out.password = password or temp_password()
        add(Step(f"create {u}", [
            "useradd", "--create-home", "--home-dir", os.path.join(policy.home_root, u),
            "--shell", policy.shell, "--comment", comment_for(action.display_name, action.employee_id),
            "--groups", ",".join(action.groups), u,
        ]))
        add(Step(f"set a temporary password for {u}", ["chpasswd"], stdin=f"{u}:{out.password}\n"))
        add(Step(f"make {u} choose a new password at first login", ["chage", "--lastday", "0", u]))
    elif action.kind == "enable":
        out.password = password or temp_password()
        add(Step(f"unlock {u}", ["usermod", "--unlock", u]))
        add(Step(f"remove the expiry date from {u}", ["chage", "--expiredate", "-1", u]))
        add(Step(f"give {u} a login shell again", ["usermod", "--shell", policy.shell, u]))
        add(Step(f"set a temporary password for {u}", ["chpasswd"], stdin=f"{u}:{out.password}\n"))
        add(Step(f"make {u} choose a new password at first login", ["chage", "--lastday", "0", u]))
    elif action.kind == "rename":
        add(Step(f"rename {u} to {action.display_name}",
                 ["usermod", "--comment", comment_for(action.display_name, action.employee_id), u]))
    elif action.kind == "add_groups":
        for g in action.groups:
            add(Step(f"add {u} to {g}", ["gpasswd", "--add", u, g]))
    elif action.kind == "remove_groups":
        for g in action.groups:
            add(Step(f"remove {u} from {g}", ["gpasswd", "--delete", u, g]))
    elif action.kind == "disable":
        archive = archive_path(policy, u, today)
        add(Step(f"lock {u}'s password", ["usermod", "--lock", u]))
        add(Step(f"expire {u} from {today}", ["chage", "--expiredate", today.isoformat(), u]))
        add(Step(f"take away {u}'s login shell", ["usermod", "--shell", policy.nologin_shell, u]))
        add(Step(f"end {u}'s sessions", ["loginctl", "terminate-user", u], may_fail=True))
        for g in action.groups:
            add(Step(f"remove {u} from {g}", ["gpasswd", "--delete", u, g]))
        home = os.path.join(policy.home_root, u)
        add(Step(f"create {policy.archive_dir}", ["install", "-d", "-m", "700", policy.archive_dir]))
        add(Step(f"archive {home} to {archive}", ["tar", "-czf", archive, "-C", policy.home_root, u],
                 check=lambda: None if os.path.isdir(home) else f"{home} doesn't exist"))
        add(Step(f"make {archive} readable by root only", ["chmod", "600", archive]))
    elif action.kind == "delete":
        def archived() -> str | None:
            if has_archive(policy, u, action.since):
                return None
            return f"no archive of {u}'s home in {policy.archive_dir}; refusing to delete"
        add(Step(f"check {u}'s home was archived", check=archived))
        add(Step(f"delete {u} and their home folder", ["userdel", "--remove", u]))
    else:
        raise ValueError(action.kind)
    return out


def preview(plan: Plan, policy: Policy) -> list[tuple[Action, list[str]]]:
    """The commands apply would run, with passwords left out."""
    result = []
    for action in plan.actions:
        steps = steps_for(action, policy, plan.today, password="********")
        lines = []
        for s in steps.steps:
            if s.argv:
                cmd = " ".join(_quote(a) for a in s.argv)
                if s.stdin:
                    cmd = f"echo '{action.username}:********' | {cmd}"
                lines.append(cmd)
        result.append((action, lines))
    return result


def _quote(arg: str) -> str:
    if arg and all(c.isalnum() or c in "-_./=,:@" for c in arg):
        return arg
    return "'" + arg.replace("'", "'\\''") + "'"


@dataclass
class StepResult:
    action: Action
    step: str
    ok: bool
    error: str = ""
    skipped: bool = False


def run(plan: Plan, policy: Policy, audit=None, runner=None) -> tuple[list[StepResult], dict[str, str]]:
    """Run every action. A failed step stops that action; the others still run."""
    runner = runner or _subprocess_runner
    results: list[StepResult] = []
    passwords: dict[str, str] = {}
    for action in plan.actions:
        steps = steps_for(action, policy, plan.today)
        failed = False
        for step in steps.steps:
            if failed:
                results.append(StepResult(action, step.describe, False, "earlier step failed", skipped=True))
                continue
            error = step.check() if step.check else None
            if error is None and step.argv:
                error = runner(step.argv, step.stdin)
            if error and step.may_fail:
                results.append(StepResult(action, step.describe, True, f"ignored: {error}"))
                if audit:
                    audit.record(action, step.describe, True, f"ignored: {error}")
                continue
            ok = error is None
            results.append(StepResult(action, step.describe, ok, error or ""))
            if audit:
                audit.record(action, step.describe, ok, error or "")
            failed = not ok
        if not failed and steps.password:
            passwords[action.username] = steps.password
    return results, passwords


def _subprocess_runner(argv: list[str], stdin: str | None) -> str | None:
    try:
        done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        return f"{argv[0]} isn't installed"
    except subprocess.TimeoutExpired:
        return f"{argv[0]} timed out"
    if done.returncode != 0:
        return (done.stderr or done.stdout).strip()[:300] or f"{argv[0]} exited with {done.returncode}"
    return None
