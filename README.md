# onboard-offboard

[![tests](https://github.com/LEONARD-CCNA/onboard-offboard/actions/workflows/tests.yml/badge.svg)](https://github.com/LEONARD-CCNA/onboard-offboard/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

`staffctl` keeps staff accounts in step with HR. Give it the staff list HR already exports and a short access
policy. It works out who has started, who has changed role and who has left, and shows the plan for review.
Then it makes the changes the same way every time:

- **Starters** get an account, the groups for their department and job title, and a temporary password they
  must change at first login.
- **Movers** gain their new department's access and lose the old one.
- **Leavers** are locked out the day after their last day. Their sessions are ended, their access removed and
  their home folder archived. The account is deleted after a retention period.
- **People who come back** get their old account re-enabled rather than a second one.

It works on Linux accounts directly. For Active Directory it writes a PowerShell script to review and run.

![Example plan](docs/plan.png)

**[Open the example plan](https://leonard-ccna.github.io/onboard-offboard/sample-plan.html)**, made from
[an invented office's staff list](examples/staff.csv) and [policy](examples/policy.toml).

## Why

Joiners and leavers are where small offices get hurt. Someone who left months ago still has VPN access, a
new starter waits two days for a login, and a person who changed department keeps everything they ever had.
Doing it by hand from an HR email means it's done differently each time and nobody can say afterwards
what was changed. Here HR's list is the input, the policy decides access, and every step is logged.

## Quick start

```bash
pip install git+https://github.com/LEONARD-CCNA/onboard-offboard.git

staffctl check staff.csv --policy policy.toml               # validate both files
sudo staffctl plan staff.csv --policy policy.toml --linux   # what would change on this machine
sudo staffctl apply staff.csv --policy policy.toml          # shows the commands, changes nothing
sudo staffctl apply staff.csv --policy policy.toml --yes    # makes the changes
```

For Active Directory, export the directory on a domain-joined admin machine, then plan and write the script:

```powershell
.\ad\Export-DirectoryState.ps1 -SearchBase 'OU=Staff,DC=example,DC=local' -Out directory.json
```

```bash
staffctl script staff.csv --policy policy.toml --state directory.json --out changes.ps1
```

```powershell
.\changes.ps1           # lists every step, changes nothing, doesn't need AD
.\changes.ps1 -Apply    # makes the changes and logs each step
```

[`examples/ad-changes.ps1`](examples/ad-changes.ps1) is the script for the example office.

## The two input files

**The staff list** is the CSV HR already has. Required columns are `employee_id`, `first_name`, `last_name`,
`department`, `title`, `start_date` and `end_date` (blank while someone works there); `manager_id` is
optional. Dates can be `2026-12-31` or `31/12/2026`, and files saved by Excel on Windows are read correctly.

**The policy** says what access each role gets:

```toml
[accounts]
username = "{first_initial}{last}"        # Grace Wanjiru -> gwanjiru
base_groups = ["staff", "printers"]
protected_users = ["itadmin", "backup"]   # never touched
privileged_groups = ["sudo", "wheel", "Domain Admins"]

[leavers]
max_missing = 2
delete_after_days = 90

[departments]
Finance = ["finance", "finance-share"]
Sales = ["sales", "crm-users"]

[titles]
"Finance Manager" = ["finance-approvers"]
```

Accounts are matched to people by employee ID, which `staffctl` stores in the account itself (the comment
field on Linux, `EmployeeID` in AD). So a name change renames the account's display name instead of creating
a new account, and accounts without an ID (admins, service accounts) are never touched. There's no separate
database that could drift away from what's really on the system.

## Safety checks

Account changes are hard to undo, so the tool refuses rather than guesses:

| Situation | What happens |
| --- | --- |
| A row with a bad date, a duplicate ID, or a name containing `:` `,` `[` `$(` or a line break | The whole file is rejected, listing every problem at once |
| Someone's department isn't in the policy | The plan is blocked, since their access can't be worked out |
| More people than `max_missing` have vanished from the staff list | The plan is blocked. A cut-off export would otherwise disable half the company. `--accept-missing` overrides |
| A change grants a privileged group (`sudo`, `Domain Admins`) | Nothing is applied without `--approve-privileged` |
| Someone has a privileged group the policy doesn't give their role | Reported for a person to check, not silently removed |
| An account is past the retention period | Deleted only with `--allow-delete`, and on Linux only if there is an archive of that exact home folder made since the account was disabled |
| `apply` without `--yes` | Shows the exact commands and stops |

Passwords never appear in a plan, report, script or log. On Linux, temporary passwords go to a CSV readable
by root only. In the AD script they're created when it runs, and the CSV is locked to the person running it
before anything is written to it.

## What it runs

`staffctl plan --show-commands` lists every command. On Linux they're standard tools, run directly rather than
through a shell, so a name can't inject a command:

| Change | Commands |
| --- | --- |
| Starter | `useradd --create-home --comment "Grace Wanjiru [E1001]" --groups ...`, `chpasswd`, `chage --lastday 0` |
| Mover | `gpasswd --add`, `gpasswd --delete`, `usermod --comment` |
| Leaver | `usermod --lock`, `chage --expiredate`, `usermod --shell /usr/sbin/nologin`, `loginctl terminate-user`, `gpasswd --delete`, `tar` the home folder (mode 600) |
| Returning | `usermod --unlock`, `chage --expiredate -1`, new temporary password |
| Delete | check their own archive exists and dates from this departure, then `userdel --remove` |

In AD the same changes use `New-ADUser`, `Add-ADGroupMember`, `Remove-ADGroupMember`, `Disable-ADAccount`,
`Set-ADAccountExpiration`, a random password reset, a description saying why, `Move-ADObject` to a leavers
OU, and `Remove-ADUser`. Every value is quoted for PowerShell, including the curly apostrophes that
PowerShell also treats as quote marks.

Each step is appended to an audit log as one JSON line:

```json
{"time": "2026-12-18T07:02:11Z", "by": "leonard", "change": "disable", "user": "fchebet", "employee_id": "E1003", "step": "lock fchebet's password", "ok": true}
```

If a step fails, the rest of that person's steps are skipped and the other people are still processed. Running
the same staff list again changes nothing.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

65 tests cover the staff list checks (including hostile names and Excel encodings), every planning case,
the commands for each change, the audit log, PowerShell quoting, and the reports.

GitHub Actions also does it for real on every push:

- **Real accounts:** [`tools/run_e2e.sh`](tools/run_e2e.sh) runs `staffctl apply` as root on a throwaway Ubuntu
  machine through four "days": three people start; one is renamed, one moves department and one leaves; the
  leaver is deleted after the retention period; and someone who left comes back.
  [`tools/verify_e2e.py`](tools/verify_e2e.py) then checks the real `/etc/passwd`, `/etc/shadow` and group
  files: passwords locked, accounts expired, access removed, archives readable by root only, and no
  password anywhere in the audit log.
- **The AD script:** the generated script is parsed with PowerShell's own parser and run in preview mode.

## What I practised

| Course | Where it shows up |
| --- | --- |
| Google IT Support: System Administration | user and group management, directory services, onboarding and offboarding |
| Google IT Support: IT Security | least privilege, removing access on the day someone leaves, audit trails |
| Google IT Support: Operating Systems | `/etc/passwd`, `/etc/shadow`, `/etc/group`, `useradd` and `chage` |
| Cisco Network Defense | access control, privileged accounts, logging changes |
| KCA University: Software Testing | planning separated from doing so it can be tested; end-to-end tests on a real system |

## Limitations

- Linux local accounts and Active Directory only. Microsoft 365 / Entra ID licences and mailboxes aren't
  handled, and AD home folders on file servers aren't archived.
- The AD script has been checked with PowerShell's parser and its preview mode, but not run against a real
  domain controller in CI.
- One account per person. Nothing yet sends the new starter's manager a welcome message.

## License

[MIT](LICENSE) © 2026 Leonard Kiprotich
