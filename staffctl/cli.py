"""Command line: staffctl check | plan | apply | script"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path

from . import __version__
from .audit import AuditLog, write_credentials
from .linux import preview, run
from .planner import make_plan
from .policy import PolicyError, load_policy
from .powershell import render
from .report import summary_sentence, to_html, to_json, to_text
from .roster import RosterError, load_roster
from .state import StateError, read_json, read_linux


def _write(path: str, text: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


def _today(args) -> date:
    return date.fromisoformat(args.today) if args.today else date.today()


def _load(args, directory):
    policy = load_policy(args.policy)
    roster = load_roster(args.roster)
    plan = make_plan(roster, policy, directory, _today(args), accept_missing=args.accept_missing)
    return policy, plan


def _gate(plan, args) -> str | None:
    """Reasons a plan can't be carried out as it stands."""
    if plan.blockers:
        return "the plan is blocked:\n  " + "\n  ".join(plan.blockers)
    if plan.needs_approval and not args.approve_privileged:
        who = ", ".join(f"{a.username or a.groups[0]} ({', '.join(a.privileged)})" for a in plan.needs_approval)
        return f"these changes grant admin rights and need --approve-privileged: {who}"
    return None


def _drop_deletes(plan, args) -> None:
    if args.allow_delete:
        return
    deletes = [a for a in plan.actions if a.kind == "delete"]
    if deletes:
        plan.actions = [a for a in plan.actions if a.kind != "delete"]
        plan.notes.append(
            f"Not deleting {', '.join(a.username for a in deletes)} this time: deleting needs --allow-delete."
        )


def cmd_check(args) -> int:
    policy = load_policy(args.policy)
    roster = load_roster(args.roster)
    today = _today(args)
    counts = {"active": 0, "future": 0, "left": 0}
    for e in roster:
        counts[e.status(today)] += 1
    unknown = sorted({e.department for e in roster if policy.departments and e.department not in policy.departments})
    print(f"{args.roster}: {len(roster)} people ({counts['active']} working, {counts['future']} not started yet, "
          f"{counts['left']} left). {args.policy}: {len(policy.departments)} departments, "
          f"{len(policy.managed_groups)} groups.")
    if unknown:
        print("Departments missing from the policy: " + ", ".join(unknown))
        return 1
    return 0


def cmd_plan(args) -> int:
    directory = read_linux(_today(args)) if args.linux else read_json(args.state)
    policy, plan = _load(args, directory)
    commands = preview(plan, policy) if args.show_commands else None
    if args.html:
        _write(args.html, to_html(plan, commands))
    if args.json:
        _write(args.json, to_json(plan))
    if not args.quiet:
        sys.stdout.write(to_text(plan, commands))
    return 2 if plan.blockers else 0


def cmd_apply(args) -> int:
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        raise PermissionError("apply changes accounts, so it has to run as root (sudo)")
    today = _today(args)
    directory = read_linux(today)
    policy, plan = _load(args, directory)
    _drop_deletes(plan, args)
    problem = _gate(plan, args)
    if problem:
        sys.stdout.write(to_text(plan))
        print(f"\nNot applied: {problem}", file=sys.stderr)
        return 2
    if not args.yes:
        sys.stdout.write(to_text(plan, preview(plan, policy)))
        print("\nNothing changed. Run again with --yes to apply this plan.")
        return 0
    if not plan.actions:
        sys.stdout.write(to_text(plan))
        return 0

    audit = AuditLog(args.audit_log)
    try:
        results, passwords = run(plan, policy, audit=audit)
    finally:
        audit.close()
    if passwords:
        names = {a.username: a.display_name for a in plan.actions}
        cred = args.credentials_out or f"new-passwords-{today:%Y%m%d}.csv"
        write_credentials(cred, passwords, names)
        print(f"Temporary passwords for {len(passwords)} account(s) saved to {cred} (owner-only). "
              "Hand them over in person, then delete the file.")
    if args.html:
        _write(args.html, to_html(plan, results=results))
    if args.json:
        _write(args.json, to_json(plan, results))
    sys.stdout.write(to_text(plan, results=results))
    print(f"Audit log: {args.audit_log}")
    return 1 if any(not r.ok and not r.skipped for r in results) else 0


def cmd_script(args) -> int:
    policy, plan = _load(args, read_json(args.state))
    _drop_deletes(plan, args)
    problem = _gate(plan, args)
    if problem:
        sys.stdout.write(to_text(plan))
        print(f"\nNo script written: {problem}", file=sys.stderr)
        return 2
    _write(args.out, render(plan, policy, name=Path(args.out).name))
    if args.html:
        _write(args.html, to_html(plan))
    print(f"{summary_sentence(plan)} Script written to {args.out}; run it without -Apply first to review.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="staffctl",
        description="Create, change and remove staff accounts from an HR staff list and an access policy.",
    )
    parser.add_argument("--version", action="version", version=f"staffctl {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("roster", help="staff list exported from HR (CSV)")
    common.add_argument("--policy", required=True, help="access policy (TOML)")
    common.add_argument("--today", metavar="YYYY-MM-DD", help="plan as if it were this day")

    changes = argparse.ArgumentParser(add_help=False)
    changes.add_argument("--accept-missing", action="store_true",
                         help="disable accounts of everyone missing from the staff list, however many")

    risky = argparse.ArgumentParser(add_help=False)
    risky.add_argument("--approve-privileged", action="store_true", help="allow changes that grant admin rights")
    risky.add_argument("--allow-delete", action="store_true", help="delete leavers past the retention period")

    p = sub.add_parser("check", parents=[common], help="check the staff list and policy")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("plan", parents=[common, changes], help="show what would change")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--linux", action="store_true", help="compare with this machine's accounts (needs sudo)")
    src.add_argument("--state", metavar="FILE", help="compare with an exported directory (JSON)")
    p.add_argument("--show-commands", action="store_true", help="list the Linux commands apply would run")
    p.add_argument("--html", metavar="FILE")
    p.add_argument("--json", metavar="FILE")
    p.add_argument("-q", "--quiet", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", parents=[common, changes, risky], help="make the changes on this Linux machine")
    p.add_argument("--yes", action="store_true", help="really make the changes")
    p.add_argument("--credentials-out", metavar="FILE", help="where to save temporary passwords")
    p.add_argument("--audit-log", metavar="FILE", default="staffctl-audit.jsonl")
    p.add_argument("--html", metavar="FILE")
    p.add_argument("--json", metavar="FILE")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("script", parents=[common, changes, risky],
                       help="write a PowerShell script for Active Directory")
    p.add_argument("--state", metavar="FILE", required=True, help="directory exported by ad/Export-DirectoryState.ps1")
    p.add_argument("--out", metavar="FILE", required=True)
    p.add_argument("--html", metavar="FILE")
    p.set_defaults(func=cmd_script)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except RosterError as exc:
        print(f"staffctl: {exc}:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    except (PolicyError, StateError, PermissionError, ValueError, OSError) as exc:
        print(f"staffctl: {exc}", file=sys.stderr)
        return 1
