import json
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from staffctl import cli
from staffctl.audit import AuditLog, write_credentials
from staffctl.linux import preview, run, steps_for, temp_password
from staffctl.planner import Action, Plan
from staffctl.policy import parse_policy
from staffctl.powershell import q, render
from staffctl.report import to_html, to_json, to_text
from tests.test_planner import TODAY, acct, directory, make_plan, staff, POLICY

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def office_plan():
    from staffctl.policy import load_policy
    from staffctl.roster import load_roster
    from staffctl.state import read_json
    policy = load_policy(str(EXAMPLES / "policy.toml"))
    plan = make_plan(load_roster(str(EXAMPLES / "staff.csv")), policy, read_json(str(EXAMPLES / "directory.json")), TODAY)
    return policy, plan


# --- Linux steps ----------------------------------------------------------------

def test_create_user_commands():
    a = Action("create_user", "gwanjiru", "E1", "Grace Wanjiru", groups=["finance", "staff"])
    s = steps_for(a, POLICY, TODAY, password="pw")
    argv = [st.argv for st in s.steps]
    assert argv[0] == ["useradd", "--create-home", "--home-dir", "/home/gwanjiru", "--shell", "/bin/bash",
                       "--comment", "Grace Wanjiru [E1]", "--groups", "finance,staff", "gwanjiru"]
    assert s.steps[1].stdin == "gwanjiru:pw\n" and argv[1] == ["chpasswd"]
    assert argv[2] == ["chage", "--lastday", "0", "gwanjiru"]


def test_disable_commands_lock_expire_and_archive():
    a = Action("disable", "fchebet", "E3", "Faith Chebet", groups=["staff"])
    cmds = [st.argv for st in steps_for(a, POLICY, TODAY).steps]
    assert ["usermod", "--lock", "fchebet"] in cmds
    assert ["chage", "--expiredate", "2026-12-18", "fchebet"] in cmds
    assert ["gpasswd", "--delete", "fchebet", "staff"] in cmds
    assert ["tar", "-czf", "/srv/leavers/fchebet-20261218.tar.gz", "-C", "/home", "fchebet"] in cmds


def test_delete_refuses_without_an_archive(tmp_path):
    policy = parse_policy({"leavers": {"archive_dir": str(tmp_path)}})
    s = steps_for(Action("delete", "ewambui"), policy, TODAY)
    assert "refusing to delete" in s.steps[0].check()
    (tmp_path / "ewambui-20260901.tar.gz").write_bytes(b"x")
    assert s.steps[0].check() is None


def test_temp_passwords_are_strong_and_different():
    pws = {temp_password() for _ in range(50)}
    assert len(pws) == 50
    assert all(len(p) == 16 for p in pws)


def test_preview_hides_passwords():
    policy, plan = office_plan()
    text = "\n".join(line for _, lines in preview(plan, policy) for line in lines)
    assert "echo 'makinyi:********' | chpasswd" in text
    assert "useradd" in text and "gpasswd --delete botieno sales" in text


def test_run_stops_an_action_at_its_first_failure_but_continues_with_others(tmp_path):
    plan = Plan(TODAY, actions=[
        Action("add_groups", "aaa", "E1", "A", groups=["g1", "g2"]),
        Action("rename", "bbb", "E2", "B B"),
    ])
    calls = []

    def runner(argv, stdin):
        calls.append(argv)
        return "no such group" if argv[-1] == "g1" else None

    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    results, _ = run(plan, POLICY, audit=audit, runner=runner)
    audit.close()
    assert [(r.step, r.ok, r.skipped) for r in results] == [
        ("add aaa to g1", False, False), ("add aaa to g2", False, True), ("rename bbb to B B", True, False)]
    assert len(calls) == 2
    log = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert log[0]["ok"] is False and log[0]["error"] == "no such group"
    assert log[1]["user"] == "bbb"


def test_passwords_are_returned_but_never_logged(tmp_path):
    plan = Plan(TODAY, actions=[Action("create_user", "gwanjiru", "E1", "Grace Wanjiru", groups=["staff"])])
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    _, passwords = run(plan, POLICY, audit=audit, runner=lambda argv, stdin: None)
    audit.close()
    assert passwords["gwanjiru"] not in (tmp_path / "audit.jsonl").read_text()
    cred = tmp_path / "pw.csv"
    write_credentials(str(cred), passwords, {"gwanjiru": "Grace Wanjiru"})
    assert passwords["gwanjiru"] in cred.read_text()
    if os.name == "posix":
        assert oct(cred.stat().st_mode & 0o777) == "0o600"


def test_no_password_for_an_account_that_failed_to_create():
    plan = Plan(TODAY, actions=[Action("create_user", "x", "E1", "X Y", groups=["staff"])])
    _, passwords = run(plan, POLICY, runner=lambda argv, stdin: "useradd failed" if argv[0] == "useradd" else None)
    assert passwords == {}


def test_commands_are_run_without_a_shell():
    """A hostile name would need a shell to do harm; no step ever uses one."""
    policy, plan = office_plan()
    for action in plan.actions:
        for st in steps_for(action, policy, TODAY).steps:
            if st.argv:
                assert st.argv[0] not in ("sh", "bash", "/bin/sh") and isinstance(st.argv, list)


# --- PowerShell ------------------------------------------------------------------

@pytest.mark.parametrize("raw,quoted", [
    ("O'Brien", "'O''Brien'"),
    ("Ng\u2019ang\u2019a", "'Ng\u2019\u2019ang\u2019\u2019a'"),
    ("$(Remove-Item C:\\)", "'$(Remove-Item C:\\)'"),
])
def test_powershell_quoting(raw, quoted):
    assert q(raw) == quoted


def test_powershell_refuses_line_breaks():
    with pytest.raises(ValueError):
        q("a\nb")


def test_script_has_no_passwords_and_previews_by_default():
    policy, plan = office_plan()
    script = render(plan, policy)
    assert "param(" in script and "[switch]$Apply" in script
    assert "WOULD $Description" in script
    assert "New-ADUser -Name 'Mercy Akinyi'" in script
    assert "-EmployeeID 'E1005'" in script
    assert "Disable-ADAccount -Identity 'fchebet'" in script
    assert "Move-ADObject -TargetPath 'OU=Leavers,DC=example,DC=local'" in script
    assert "Remove-ADUser -Identity 'ewambui'" in script
    assert "TemporaryPassword = $pw" in script and "AsPlainText -Force" in script
    # the credentials file is locked down before anything is written to it
    assert script.index("Set-Acl $CredentialFile") < script.index("Export-Csv -Path $CredentialFile")


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell isn't installed")
def test_generated_script_parses(tmp_path):
    policy, plan = office_plan()
    path = tmp_path / "changes.ps1"
    path.write_text(render(plan, policy), encoding="utf-8")
    check = ("$e = $null; [System.Management.Automation.Language.Parser]::ParseFile("
             f"'{path}', [ref]$null, [ref]$e) | Out-Null; if ($e.Count) {{ $e | ForEach-Object Message; exit 1 }}")
    done = subprocess.run(["pwsh", "-NoProfile", "-Command", check], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr
    preview_run = subprocess.run(["pwsh", "-NoProfile", "-File", str(path)], capture_output=True, text=True,
                                 cwd=tmp_path)
    assert preview_run.returncode == 0, preview_run.stdout + preview_run.stderr
    assert "WOULD create makinyi" in preview_run.stdout
    assert not list(tmp_path.glob("new-passwords-*.csv"))


# --- reports and command line ------------------------------------------------------

def test_html_escapes_and_mentions_no_passwords():
    d = directory(acct("x", "E1", "<b>Old</b>"))
    plan = make_plan(staff("E1,Ann,Mwangi,Sales,Rep,2020-01-01,"), POLICY, d, TODAY)
    page = to_html(plan)
    assert "<b>Old</b>" not in page and "&lt;b&gt;Old&lt;/b&gt;" in page
    assert "default-src 'none'" in page


def test_text_and_json_reports():
    policy, plan = office_plan()
    text = to_text(plan)
    assert text.splitlines()[1].startswith("2 new starters, 1 returning starter, 2 people changing role")
    assert "NEEDS APPROVAL" in text and "pkariuki: sudo" in text
    data = json.loads(to_json(plan))
    assert data["summary"]["leavers"] == 2 and data["target"] == "ad"


def test_cli_plan_and_script(tmp_path, capsys):
    args = [str(EXAMPLES / "staff.csv"), "--policy", str(EXAMPLES / "policy.toml"), "--today", "2026-12-18"]
    assert cli.main(["check", *args]) == 0
    assert cli.main(["plan", *args, "--state", str(EXAMPLES / "directory.json"),
                     "--html", str(tmp_path / "p.html"), "--json", str(tmp_path / "p.json"), "-q"]) == 0
    assert (tmp_path / "p.html").read_text().count('class="kind') == 11
    out = tmp_path / "changes.ps1"
    assert cli.main(["script", *args, "--state", str(EXAMPLES / "directory.json"), "--out", str(out)]) == 2
    assert "--approve-privileged" in capsys.readouterr().err and not out.exists()
    assert cli.main(["script", *args, "--state", str(EXAMPLES / "directory.json"), "--out", str(out),
                     "--approve-privileged"]) == 0
    assert "Remove-ADUser" not in out.read_text()     # deleting needs --allow-delete


def test_committed_examples_are_up_to_date(tmp_path):
    out = tmp_path / "ad-changes.ps1"
    cli.main(["script", str(EXAMPLES / "staff.csv"), "--policy", str(EXAMPLES / "policy.toml"), "--today",
              "2026-12-18", "--state", str(EXAMPLES / "directory.json"), "--out", str(out),
              "--approve-privileged", "--allow-delete"])
    assert out.read_text() == (EXAMPLES / "ad-changes.ps1").read_text()


def test_cli_reports_roster_problems(tmp_path, capsys):
    bad = tmp_path / "bad.csv"
    bad.write_text("employee_id,first_name,last_name,department,title,start_date,end_date\nE1,A:b,C,IT,T,2026-01-01,\n")
    assert cli.main(["check", str(bad), "--policy", str(EXAMPLES / "policy.toml")]) == 1
    assert "has characters a name can't contain" in capsys.readouterr().err


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user")
def test_apply_refuses_without_root(capsys):
    assert cli.main(["apply", str(EXAMPLES / "staff.csv"), "--policy", str(EXAMPLES / "policy.toml")]) == 1
    assert "root" in capsys.readouterr().err


def test_delete_isnt_fooled_by_someone_elses_or_an_old_archive(tmp_path):
    policy = parse_policy({"leavers": {"archive_dir": str(tmp_path)}})
    check = steps_for(Action("delete", "jane", since=date(2026, 9, 1)), policy, TODAY).steps[0].check
    (tmp_path / "jane-doe-20260905.tar.gz").write_bytes(b"x")  # jane-doe's home, not jane's
    assert "refusing to delete" in check()
    (tmp_path / "jane-20250301.tar.gz").write_bytes(b"x")      # from the first time she left
    assert "refusing to delete" in check()
    (tmp_path / "jane-20260901.tar.gz").write_bytes(b"x")
    assert check() is None


def test_delete_without_an_archive_folder_is_refused(tmp_path):
    policy = parse_policy({"leavers": {"archive_dir": str(tmp_path / "missing")}})
    assert "refusing to delete" in steps_for(Action("delete", "jane"), policy, TODAY).steps[0].check()
