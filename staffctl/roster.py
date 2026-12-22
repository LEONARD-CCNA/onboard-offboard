"""Reads the HR staff list (a CSV export) and checks it before anything is changed."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

REQUIRED = ["employee_id", "first_name", "last_name", "department", "title", "start_date", "end_date"]

# Letters from any language, joined by single spaces, hyphens, apostrophes or full stops.
# Colons, commas, brackets, quotes and control characters are refused because names end up
# in /etc/passwd, in commands and in a PowerShell script.
NAME = re.compile(r"^[^\W\d_]+(?:(?:\. |[ '\u2019\-.])[^\W\d_]+)*\.?$")
EMPLOYEE_ID = re.compile(r"^[A-Za-z0-9-]{1,20}$")
TEXT = re.compile(r"^[\w &/()'.,-]{1,64}$")


class RosterError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(f"{len(problems)} problem(s) in the staff list")


@dataclass(frozen=True)
class Employee:
    employee_id: str
    first_name: str
    last_name: str
    department: str
    title: str
    start_date: date
    end_date: date | None
    manager_id: str | None = None

    @property
    def display_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    def status(self, today: date) -> str:
        """active, future (hasn't started) or left (worked their last day)."""
        if self.start_date > today:
            return "future"
        if self.end_date is not None and self.end_date < today:
            return "left"
        return "active"


def parse_date(text: str) -> date:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"{text!r} isn't a date (use 2026-12-31 or 31/12/2026)")


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")  # Excel's "CSV" on Windows


def parse_roster(text: str, source: str = "staff list") -> list[Employee]:
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in headers]
    if missing:
        raise RosterError([f"{source} has no column(s): {', '.join(missing)}"])
    reader.fieldnames = headers

    problems: list[str] = []
    employees: list[Employee] = []
    seen: dict[str, int] = {}
    for line, row in enumerate(reader, start=2):
        row = {k: (v or "").strip() for k, v in row.items() if k}
        if not any(row.values()):
            continue
        where = f"line {line}"
        bad = []
        emp_id = row["employee_id"]
        if not EMPLOYEE_ID.match(emp_id):
            bad.append(f"employee_id {emp_id!r} must be 1-20 letters, digits or hyphens")
        elif emp_id.upper() in seen:
            bad.append(f"employee_id {emp_id} is also on line {seen[emp_id.upper()]}")
        else:
            seen[emp_id.upper()] = line
        for field in ("first_name", "last_name"):
            value = unicodedata.normalize("NFC", row[field])
            row[field] = value
            if not NAME.match(value):
                bad.append(f"{field} {value!r} has characters a name can't contain")
        for field in ("department", "title"):
            if not TEXT.match(row[field]):
                bad.append(f"{field} {row[field]!r} is empty or has unusual characters")
        start = end = None
        try:
            start = parse_date(row["start_date"])
        except ValueError as exc:
            bad.append(f"start_date: {exc}")
        if row["end_date"]:
            try:
                end = parse_date(row["end_date"])
            except ValueError as exc:
                bad.append(f"end_date: {exc}")
        if start and end and end < start:
            bad.append(f"end_date {end} is before start_date {start}")
        if bad:
            problems.extend(f"{where} ({emp_id or 'no id'}): {b}" for b in bad)
            continue
        employees.append(Employee(
            employee_id=emp_id, first_name=row["first_name"], last_name=row["last_name"],
            department=row["department"], title=row["title"], start_date=start, end_date=end,
            manager_id=row.get("manager_id") or None,
        ))

    ids = {e.employee_id.upper() for e in employees}  # as everywhere else, "e12" and "E12" are one person
    for e in employees:
        if e.manager_id and e.manager_id.upper() not in ids:
            problems.append(f"{e.employee_id}: manager_id {e.manager_id} isn't in the staff list")
    if problems:
        raise RosterError(problems)
    if not employees:
        raise RosterError([f"{source} has no staff in it"])
    return employees


def load_roster(path: str) -> list[Employee]:
    with open(path, "rb") as fh:
        return parse_roster(_decode(fh.read()), source=path)


# --- usernames ----------------------------------------------------------------

def ascii_fold(text: str) -> str:
    """'Wanjikũ O'Brien-Njoroge' -> 'wanjikuobriennjoroge'."""
    decomposed = unicodedata.normalize("NFKD", text)
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in decomposed if not unicodedata.combining(c)).lower())


def base_username(emp: Employee, pattern: str, max_length: int = 20) -> str:
    first, last = ascii_fold(emp.first_name), ascii_fold(emp.last_name)
    if not first or not last:
        raise ValueError(f"{emp.employee_id}: can't make a username from {emp.display_name!r}")
    name = pattern.format(first=first, last=last, first_initial=first[0], last_initial=last[0])
    name = re.sub(r"[^a-z0-9._-]", "", name.lower())
    if not name or not name[0].isalpha():
        name = "u" + name
    return name[:max_length]


def unique_username(base: str, taken: set[str], max_length: int = 20) -> str:
    if base not in taken:
        return base
    n = 2
    while True:
        suffix = str(n)
        candidate = base[: max_length - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        n += 1
