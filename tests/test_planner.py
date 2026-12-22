from datetime import date
from pathlib import Path

import pytest

from staffctl.planner import make_plan
from staffctl.policy import PolicyError, load_policy, parse_policy
from staffctl.roster import parse_roster
from staffctl.state import Account, Directory, parse_linux, read_json

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
TODAY = date(2026, 12, 18)
HEADER = "employee_id,first_name,last_name,department,title,start_date,end_date\n"

POLICY = parse_policy({
    "accounts": {"base_groups": ["staff"], "protected_users": ["itadmin"]},
    "leavers": {"max_missing": 1, "delete_after_days": 90},
    "departments": {"Finance": ["finance"], "Sales": ["sales"], "IT": ["it"]},
    "titles": {"IT Administrator": ["sudo"]},
})


def staff(*rows):
    return parse_roster(HEADER + "".join(r + "\n" for r in rows))


def directory(*accounts, groups=("staff", "finance", "sales", "it", "sudo")):
    return Directory("linux", {a.username: a for a in accounts}, set(groups))


def acct(username, emp_id, name, groups=(), enabled=True, disabled_on=None):
    return Account(username, emp_id, name, set(groups), enabled, disabled_on)


def kinds(plan):
    return [(a.kind, a.username) for a in plan.actions]


def test_new_starter_gets_base_department_and_title_groups():
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2026-12-01,"), POLICY, directory(), TODAY)
    [a] = plan.actions
    assert (a.kind, a.username, a.groups) == ("create_user", "gwanjiru", ["finance", "staff"])


def test_nothing_happens_before_the_start_date():
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2027-01-04,"), POLICY, directory(), TODAY)
    assert plan.actions == []
    assert "starts on 04 Jan 2027" in plan.notes[0]


def test_username_clash_with_an_unmanaged_account_and_with_another_starter():
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2026-12-01,",
                           "E2,Gideon,Wanjiru,Sales,Rep,2026-12-01,"),
                     POLICY, directory(acct("gwanjiru", None, "Old contractor")), TODAY)
    assert sorted(a.username for a in plan.actions) == ["gwanjiru2", "gwanjiru3"]


def test_reserved_names_are_never_given_out():
    plan = make_plan(staff("E1,Abel,Dmin,IT,Tech,2026-12-01,"), parse_policy({"accounts": {"username": "{first_initial}{last}"}}),
                     directory(), TODAY)
    assert plan.actions[0].username == "admin2"


def test_mover_gains_and_loses_only_managed_groups():
    d = directory(acct("botieno", "E2", "Brian Otieno", ["staff", "sales", "projector-users"]))
    plan = make_plan(staff("E2,Brian,Otieno,Finance,Accountant,2022-01-01,"), POLICY, d, TODAY)
    assert kinds(plan) == [("add_groups", "botieno"), ("remove_groups", "botieno")]
    assert plan.actions[0].groups == ["finance"]
    assert plan.actions[1].groups == ["sales"]          # projector-users isn't the policy's to remove


def test_name_change_keeps_the_same_account():
    d = directory(acct("lkamau", "E7", "Lucy Kamau", ["staff", "sales"]))
    plan = make_plan(staff("E7,Lucy,Njeri,Sales,Rep,2019-01-01,"), POLICY, d, TODAY)
    assert kinds(plan) == [("rename", "lkamau")]
    assert plan.actions[0].display_name == "Lucy Njeri"


def test_leaver_is_disabled_after_their_last_day_not_on_it():
    d = directory(acct("fchebet", "E3", "Faith Chebet", ["staff", "finance"]))
    on_last_day = make_plan(staff("E3,Faith,Chebet,Finance,Clerk,2020-01-01,2026-12-18"), POLICY, d, TODAY)
    assert on_last_day.actions == []
    after = make_plan(staff("E3,Faith,Chebet,Finance,Clerk,2020-01-01,2026-12-17"), POLICY, d, TODAY)
    [a] = after.actions
    assert a.kind == "disable" and a.groups == ["finance", "staff"]


def test_disabled_leaver_is_deleted_only_after_the_retention_period():
    row = "E9,Esther,Wambui,Finance,Clerk,2019-01-01,2026-08-31"
    recent = directory(acct("ewambui", "E9", "Esther Wambui", enabled=False, disabled_on=date(2026, 10, 1)))
    assert make_plan(staff(row), POLICY, recent, TODAY).actions == []
    old = directory(acct("ewambui", "E9", "Esther Wambui", enabled=False, disabled_on=date(2026, 9, 1)))
    assert kinds(make_plan(staff(row), POLICY, old, TODAY)) == [("delete", "ewambui")]
    no_date = directory(acct("ewambui", "E9", "Esther Wambui", enabled=False))
    plan = make_plan(staff(row), POLICY, no_date, TODAY)
    assert plan.actions == [] and "no expiry date" in plan.notes[0]


def test_rehire_reenables_the_old_account_and_restores_access():
    d = directory(acct("pkariuki", "E10", "Peter Kariuki", enabled=False, disabled_on=date(2026, 5, 1)))
    plan = make_plan(staff("E10,Peter,Kariuki,Sales,Rep,2026-12-15,"), POLICY, d, TODAY)
    assert kinds(plan) == [("enable", "pkariuki"), ("add_groups", "pkariuki")]
    assert plan.actions[1].groups == ["sales", "staff"]
    assert plan.summary()["movers"] == 0 and plan.summary()["returning"] == 1


def test_admin_rights_need_approval():
    plan = make_plan(staff("E4,Kevin,Mutua,IT,IT Administrator,2026-12-01,"), POLICY, directory(), TODAY)
    assert [a.privileged for a in plan.needs_approval] == [["sudo"]]


def test_admin_group_the_policy_manages_is_removed_from_the_wrong_role():
    d = directory(acct("kmutua", "E4", "Kevin Mutua", ["staff", "it", "sudo"]))
    plan = make_plan(staff("E4,Kevin,Mutua,IT,Technician,2023-01-01,"), POLICY, d, TODAY)
    assert [(a.kind, a.groups) for a in plan.actions] == [("remove_groups", ["sudo"])]


def test_admin_group_given_by_hand_is_reported_not_removed():
    d = directory(acct("kmutua", "E4", "Kevin Mutua", ["staff", "it", "wheel"]))
    plan = make_plan(staff("E4,Kevin,Mutua,IT,Technician,2023-01-01,"), POLICY, d, TODAY)
    assert plan.actions == []
    assert "kmutua is in wheel" in plan.warnings[0]


def test_protected_accounts_are_never_touched():
    d = directory(acct("itadmin", "E5", "IT Admin", ["staff"]))
    plan = make_plan(staff("E5,IT,Admin,IT,Tech,2020-01-01,2026-01-01"), POLICY, d, TODAY)
    assert plan.actions == [] and "protected" in plan.notes[0]


def test_people_missing_from_the_file_are_disabled_up_to_a_limit():
    one = directory(acct("jmwangi", "E90", "James Mwangi", ["staff"]))
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2020-01-01,"), POLICY, one, TODAY)
    assert ("disable", "jmwangi") in kinds(plan)
    assert plan.actions[-1].reason == "not in the staff list"


def test_a_cut_off_export_blocks_the_plan():
    many = directory(*(acct(f"user{i}", f"E9{i}", f"User {i}", ["staff"]) for i in range(5)))
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2020-01-01,"), POLICY, many, TODAY)
    assert plan.blockers and "5 active accounts" in plan.blockers[0]
    assert not any(a.kind == "disable" for a in plan.actions)
    accepted = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2020-01-01,"), POLICY, many, TODAY,
                         accept_missing=True)
    assert sum(a.kind == "disable" for a in accepted.actions) == 5


def test_unknown_department_blocks_the_plan():
    plan = make_plan(staff("E1,Grace,Wanjiru,Finanse,Accountant,2020-01-01,"), POLICY, directory(), TODAY)
    assert "'Finanse' isn't in the policy" in plan.blockers[0]


def test_missing_groups_are_created_first():
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2026-12-01,"), POLICY, directory(groups=()), TODAY)
    assert kinds(plan)[:2] == [("create_group", ""), ("create_group", "")]
    assert [a.groups[0] for a in plan.actions[:2]] == ["finance", "staff"]


def test_example_office_plan():
    from staffctl.roster import load_roster
    plan = make_plan(load_roster(str(EXAMPLES / "staff.csv")), load_policy(str(EXAMPLES / "policy.toml")),
                     read_json(str(EXAMPLES / "directory.json")), TODAY)
    assert plan.summary() == {"new_starters": 2, "returning": 1, "movers": 2, "leavers": 2,
                              "deletions": 1, "new_groups": 1}
    assert not plan.blockers


# --- state -------------------------------------------------------------------------

PASSWD = """root:x:0:0:root:/root:/bin/bash
itadmin:x:1000:1000:IT Admin:/home/itadmin:/bin/bash
gwanjiru:x:1001:1001:Grace Wanjiru [E1001],,,:/home/gwanjiru:/bin/bash
fchebet:x:1002:1002:Faith Chebet [E1003]:/home/fchebet:/usr/sbin/nologin
"""
GROUP = "staff:x:2000:gwanjiru,fchebet\nfinance:x:2001:gwanjiru\nsudo:x:27:itadmin\n"
# fchebet: locked, expired on 2026-12-01 (day 20788)
SHADOW = "root:*:20000:0:99999:7:::\nitadmin:$6$x:20000:0:99999:7:::\ngwanjiru:$6$y:20000:0:99999:7:::\nfchebet:!$6$z:20000:0:99999:7::20788:\n"


def test_reads_linux_accounts():
    d = parse_linux(PASSWD, GROUP, SHADOW, TODAY)
    g = d.accounts["gwanjiru"]
    assert (g.employee_id, g.display_name, g.groups, g.enabled) == ("E1001", "Grace Wanjiru", {"staff", "finance"}, True)
    f = d.accounts["fchebet"]
    assert f.enabled is False and f.disabled_on == date(2026, 12, 1)
    assert d.accounts["itadmin"].managed is False
    assert set(d.by_employee()) == {"E1001", "E1003"}


def test_policy_errors():
    with pytest.raises(PolicyError, match="unknown section"):
        parse_policy({"department": {}})
    with pytest.raises(PolicyError, match="unknown setting accounts.base_group"):
        parse_policy({"accounts": {"base_group": ["x"]}})
    with pytest.raises(PolicyError, match="list of group names"):
        parse_policy({"departments": {"IT": "it"}})
    with pytest.raises(PolicyError, match="first and a last"):
        parse_policy({"accounts": {"username": "{first}"}})


def test_a_leaver_who_still_manages_people_is_flagged():
    header = HEADER.strip() + ",manager_id\n"
    roster = parse_roster(header + "E1,Grace,Wanjiru,Finance,Manager,2020-01-01,2026-12-10,\n"
                                   "E2,Brian,Otieno,Finance,Accountant,2021-01-01,,e1\n"
                                   "E3,Faith,Chebet,Finance,Accountant,2021-01-01,2026-11-30,E1\n")
    plan = make_plan(roster, POLICY, directory(acct("gwanjiru", "E1", "Grace Wanjiru", {"staff", "finance"}),
                                               acct("botieno", "E2", "Brian Otieno", {"staff", "finance"})), TODAY)
    [warning] = [w for w in plan.warnings if "manager" in w]
    assert "Grace Wanjiru (E1)" in warning and "Brian Otieno" in warning and "Faith" not in warning


def test_a_deletion_remembers_when_the_account_was_disabled():
    left = date(2026, 6, 1)
    plan = make_plan(staff("E1,Grace,Wanjiru,Finance,Accountant,2020-01-01,2026-05-31"), POLICY,
                     directory(acct("gwanjiru", "E1", "Grace Wanjiru", enabled=False, disabled_on=left)), TODAY)
    [a] = plan.actions
    assert (a.kind, a.since) == ("delete", left)
