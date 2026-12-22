"""Works out what has to change: joiners, movers, leavers, rehires and deletions.

The plan is computed without touching anything, so it can be reviewed
(and attached to a ticket) before it is applied.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .policy import Policy
from .roster import Employee, base_username, unique_username
from .state import Directory

ORDER = ["create_group", "create_user", "enable", "rename", "add_groups", "remove_groups", "disable", "delete"]

LABELS = {
    "create_group": "Create group",
    "create_user": "New starter",
    "enable": "Returning starter",
    "rename": "Name change",
    "add_groups": "Add access",
    "remove_groups": "Remove access",
    "disable": "Leaver",
    "delete": "Delete account",
}

# Names that must never be handed out to a person.
RESERVED = {"root", "admin", "administrator", "guest", "daemon", "bin", "sys", "nobody", "krbtgt", "sync"}


@dataclass
class Action:
    kind: str
    username: str = ""
    employee_id: str | None = None
    display_name: str = ""
    groups: list[str] = field(default_factory=list)
    reason: str = ""
    privileged: list[str] = field(default_factory=list)
    employee: Employee | None = None
    since: date | None = None  # for a deletion, the day the account was disabled

    @property
    def label(self) -> str:
        return LABELS[self.kind]

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "username": self.username, "employee_id": self.employee_id,
            "display_name": self.display_name, "groups": self.groups, "reason": self.reason,
            "privileged": self.privileged,
        }


@dataclass
class Plan:
    today: date
    target: str = "linux"
    actions: list[Action] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    @property
    def needs_approval(self) -> list[Action]:
        return [a for a in self.actions if a.privileged]

    def count(self, kind: str) -> int:
        return sum(1 for a in self.actions if a.kind == kind)

    def summary(self) -> dict:
        return {
            "new_starters": self.count("create_user"),
            "returning": self.count("enable"),
            "movers": len({a.username for a in self.actions if a.kind in ("add_groups", "remove_groups", "rename")}
                          - {a.username for a in self.actions if a.kind in ("create_user", "enable")}),
            "leavers": self.count("disable"),
            "deletions": self.count("delete"),
            "new_groups": self.count("create_group"),
        }

    def to_dict(self) -> dict:
        return {
            "today": self.today.isoformat(), "target": self.target, "summary": self.summary(),
            "actions": [a.to_dict() for a in self.actions],
            "notes": self.notes, "warnings": self.warnings, "blockers": self.blockers,
        }


def make_plan(roster: list[Employee], policy: Policy, directory: Directory, today: date,
              accept_missing: bool = False) -> Plan:
    plan = Plan(today, directory.kind)
    by_emp = directory.by_employee()
    taken = {u.lower() for u in directory.accounts} | RESERVED
    roster_ids = {e.employee_id.upper() for e in roster}
    actions: list[Action] = []

    if policy.departments:
        for e in roster:
            if e.department not in policy.departments and e.status(today) != "left":
                plan.blockers.append(
                    f"{e.employee_id} {e.display_name}: department {e.department!r} isn't in the policy, "
                    "so their access can't be worked out. Add it to [departments] or fix the staff list."
                )

    def privileged(groups) -> list[str]:
        return sorted(set(groups) & policy.privileged_groups)

    def disable_or_delete(account, reason_left: str, emp: Employee | None):
        if account.username in policy.protected_users:
            plan.notes.append(f"{account.username} is protected; not changed ({reason_left}).")
            return
        if account.enabled:
            actions.append(Action(
                "disable", account.username, account.employee_id, account.display_name,
                groups=sorted(account.groups & policy.managed_groups), reason=reason_left, employee=emp,
            ))
            return
        if account.disabled_on is None:
            plan.notes.append(f"{account.username} is disabled but has no expiry date, so it won't be deleted automatically.")
            return
        days = (today - account.disabled_on).days
        if policy.delete_after_days and days >= policy.delete_after_days:
            actions.append(Action(
                "delete", account.username, account.employee_id, account.display_name,
                reason=f"disabled {days} days ago (policy keeps leavers {policy.delete_after_days} days)", employee=emp,
                since=account.disabled_on,
            ))
        elif policy.delete_after_days:
            plan.notes.append(
                f"{account.username} was disabled {days} days ago; it will be deleted after "
                f"{policy.delete_after_days} days."
            )

    for emp in sorted(roster, key=lambda e: e.employee_id):
        account = by_emp.get(emp.employee_id.upper())
        status = emp.status(today)
        desired = policy.groups_for(emp)

        if account and account.username in policy.protected_users:
            plan.notes.append(f"{account.username} ({emp.employee_id}) is protected; not changed.")
            continue

        if status == "future":
            if account is None:
                plan.notes.append(
                    f"{emp.display_name} ({emp.employee_id}) starts on {emp.start_date:%d %b %Y}; "
                    "the account will be created on that day."
                )
            continue

        if status == "left":
            if account:
                disable_or_delete(account, f"last day was {emp.end_date:%d %b %Y}", emp)
            continue

        # active
        if account is None:
            try:
                base = base_username(emp, policy.username, policy.username_max_length)
            except ValueError as exc:
                plan.blockers.append(str(exc))
                continue
            username = unique_username(base, taken, policy.username_max_length)
            taken.add(username)
            if username != base:
                plan.notes.append(f"{base} is taken, so {emp.display_name} gets {username}.")
            actions.append(Action(
                "create_user", username, emp.employee_id, emp.display_name, groups=sorted(desired),
                reason=f"started {emp.start_date:%d %b %Y}", privileged=privileged(desired), employee=emp,
            ))
            continue

        if not account.enabled:
            actions.append(Action(
                "enable", account.username, emp.employee_id, emp.display_name,
                reason=f"back from {emp.start_date:%d %b %Y}", employee=emp,
            ))
            current = set()  # a disabled account had its access removed
        else:
            current = account.groups

        if account.display_name != emp.display_name:
            actions.append(Action(
                "rename", account.username, emp.employee_id, emp.display_name,
                reason=f"was {account.display_name}", employee=emp,
            ))
        add = desired - current
        remove = (current & policy.managed_groups) - desired
        if add:
            actions.append(Action(
                "add_groups", account.username, emp.employee_id, emp.display_name, groups=sorted(add),
                reason=f"{emp.department}, {emp.title}", privileged=privileged(add), employee=emp,
            ))
        if remove:
            actions.append(Action(
                "remove_groups", account.username, emp.employee_id, emp.display_name, groups=sorted(remove),
                reason=f"not part of {emp.department}, {emp.title}", employee=emp,
            ))
        extra_priv = (current - policy.managed_groups) & policy.privileged_groups
        if extra_priv:
            plan.warnings.append(
                f"{account.username} is in {', '.join(sorted(extra_priv))}, which the policy doesn't give "
                f"their role ({emp.title}). Left alone; check who granted it."
            )

    # Someone who's leaving may still be down as other people's manager, and their approvals would go nowhere.
    leaving = {a.employee_id.upper(): a for a in actions if a.kind == "disable" and a.employee_id}
    for emp_id, action in sorted(leaving.items()):
        team = sorted(e.display_name for e in roster
                      if (e.manager_id or "").upper() == emp_id and e.status(today) == "active")
        if team:
            shown = ", ".join(team[:5]) + (f" and {len(team) - 5} more" if len(team) > 5 else "")
            plan.warnings.append(f"{action.display_name} ({action.employee_id}) is leaving but is still the manager of "
                                 f"{shown}. Ask HR who takes over.")

    # Accounts this tool manages whose person isn't in the staff list at all.
    missing = [a for a in directory.accounts.values()
               if a.managed and a.employee_id.upper() not in roster_ids]
    missing_enabled = [a for a in missing if a.enabled and a.username not in policy.protected_users]
    if len(missing_enabled) > policy.max_missing and not accept_missing:
        plan.blockers.append(
            f"{len(missing_enabled)} active accounts belong to people who aren't in the staff list "
            f"(the limit is {policy.max_missing}): {', '.join(sorted(a.username for a in missing_enabled))}. "
            "A cut-off export would do this. If the list is complete, run again with --accept-missing."
        )
    else:
        for account in sorted(missing, key=lambda a: a.username):
            disable_or_delete(account, "not in the staff list", None)

    # Groups the plan needs that don't exist yet.
    needed = set()
    for a in actions:
        if a.kind in ("create_user", "add_groups"):
            needed.update(a.groups)
    for group in sorted(needed - directory.groups):
        actions.append(Action("create_group", groups=[group], reason="used by the policy",
                              privileged=privileged([group])))

    plan.actions = sorted(actions, key=lambda a: (ORDER.index(a.kind), a.username, a.groups))
    return plan
