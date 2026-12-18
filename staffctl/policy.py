"""The access policy: which groups each department and job title gets.

Kept in a TOML file so the rules are reviewed like code, not remembered.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field

from .roster import Employee


class PolicyError(ValueError):
    pass


@dataclass
class Policy:
    username: str = "{first_initial}{last}"
    username_max_length: int = 20
    base_groups: list[str] = field(default_factory=lambda: ["staff"])
    departments: dict[str, list[str]] = field(default_factory=dict)
    titles: dict[str, list[str]] = field(default_factory=dict)
    privileged_groups: set[str] = field(default_factory=lambda: {"sudo", "wheel", "adm", "root", "Domain Admins"})
    protected_users: set[str] = field(default_factory=lambda: {"root"})
    max_missing: int = 3
    delete_after_days: int = 90
    # Linux
    shell: str = "/bin/bash"
    nologin_shell: str = "/usr/sbin/nologin"
    home_root: str = "/home"
    archive_dir: str = "/srv/leavers"
    # Active Directory
    ad_users_ou: str = ""
    ad_leavers_ou: str = ""
    ad_groups_ou: str = ""
    upn_suffix: str = ""

    def groups_for(self, emp: Employee) -> set[str]:
        groups = set(self.base_groups)
        groups.update(self.departments.get(emp.department, []))
        groups.update(self.titles.get(emp.title, []))
        return groups

    @property
    def managed_groups(self) -> set[str]:
        groups = set(self.base_groups)
        for lists in (self.departments.values(), self.titles.values()):
            for g in lists:
                groups.update(g)
        return groups


SECTIONS = {
    "accounts": {"username", "username_max_length", "base_groups", "protected_users", "privileged_groups"},
    "leavers": {"max_missing", "delete_after_days", "archive_dir"},
    "linux": {"shell", "nologin_shell", "home_root"},
    "active_directory": {"users_ou", "leavers_ou", "groups_ou", "upn_suffix"},
    "departments": None,
    "titles": None,
}


def _strings(value, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise PolicyError(f"{where} must be a list of group names")
    return [v.strip() for v in value]


def parse_policy(data: dict, source: str = "policy") -> Policy:
    p = Policy()
    for section, body in data.items():
        if section not in SECTIONS:
            raise PolicyError(f"{source}: unknown section [{section}]")
        if not isinstance(body, dict):
            raise PolicyError(f"{source}: [{section}] must be a table")
        allowed = SECTIONS[section]
        if allowed is not None:
            for key in body:
                if key not in allowed:
                    raise PolicyError(f"{source}: unknown setting {section}.{key}")

    acc = data.get("accounts", {})
    if "username" in acc:
        p.username = str(acc["username"])
        if not any(k in p.username for k in ("{first}", "{first_initial}")) or not any(
            k in p.username for k in ("{last}", "{last_initial}")
        ):
            raise PolicyError(f"{source}: accounts.username must use a first and a last name part")
    if "username_max_length" in acc:
        p.username_max_length = int(acc["username_max_length"])
    if "base_groups" in acc:
        p.base_groups = _strings(acc["base_groups"], "accounts.base_groups")
    if "protected_users" in acc:
        p.protected_users = set(_strings(acc["protected_users"], "accounts.protected_users")) | {"root"}
    if "privileged_groups" in acc:
        p.privileged_groups = set(_strings(acc["privileged_groups"], "accounts.privileged_groups"))

    lv = data.get("leavers", {})
    if "max_missing" in lv:
        p.max_missing = int(lv["max_missing"])
    if "delete_after_days" in lv:
        p.delete_after_days = int(lv["delete_after_days"])
    if "archive_dir" in lv:
        p.archive_dir = str(lv["archive_dir"])
    for key, value in data.get("linux", {}).items():
        setattr(p, key, str(value))
    for key, value in data.get("active_directory", {}).items():
        setattr(p, "upn_suffix" if key == "upn_suffix" else f"ad_{key}", str(value))

    p.departments = {k: _strings(v, f"departments.{k}") for k, v in data.get("departments", {}).items()}
    p.titles = {k: _strings(v, f"titles.{k}") for k, v in data.get("titles", {}).items()}
    if p.delete_after_days < 0 or p.max_missing < 0:
        raise PolicyError(f"{source}: leaver settings can't be negative")
    return p


def load_policy(path: str) -> Policy:
    with open(path, "rb") as fh:
        try:
            data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise PolicyError(f"{path}: {exc}") from None
    return parse_policy(data, path)
