from datetime import date

import pytest

from staffctl.roster import (
    RosterError, ascii_fold, base_username, load_roster, parse_date, parse_roster, unique_username,
)

HEADER = "employee_id,first_name,last_name,department,title,start_date,end_date,manager_id\n"


def roster(*rows):
    return parse_roster(HEADER + "".join(r + "\n" for r in rows))


def test_reads_valid_rows_and_dates_in_both_formats():
    staff = roster("E1,Grace,Wanjiru,Finance,Accountant,2021-03-01,,",
                   "E2,Brian,Otieno,Sales,Rep,01/02/2022,31/12/2026,E1")
    assert staff[1].start_date == date(2022, 2, 1)
    assert staff[1].end_date == date(2026, 12, 31)
    assert staff[1].manager_id == "E1"
    assert staff[0].display_name == "Grace Wanjiru"


def test_status():
    e = roster("E1,Ann,Mwangi,IT,Tech,2026-01-10,2026-06-30,")[0]
    assert e.status(date(2026, 1, 9)) == "future"
    assert e.status(date(2026, 1, 10)) == "active"
    assert e.status(date(2026, 6, 30)) == "active"   # still works on their last day
    assert e.status(date(2026, 7, 1)) == "left"


def test_every_problem_is_reported_at_once():
    with pytest.raises(RosterError) as err:
        roster(
            "E1,Grace,Wanjiru,Finance,Accountant,2021-03-01,,",
            "E1,Dup,Licate,Finance,Accountant,2021-03-01,,",
            "E3,Bad:name,Person,Finance,Accountant,2021-03-01,,",
            "E4,Late,Starter,Finance,Accountant,2026-05-01,2026-04-01,",
            "E5,No,Date,Finance,Accountant,next week,,",
            "E6,Has,Boss,Finance,Accountant,2021-03-01,,E99",
            "bad id!,Odd,Id,Finance,Accountant,2021-03-01,,",
        )
    text = "\n".join(err.value.problems)
    assert "E1 is also on line 2" in text
    assert "first_name 'Bad:name'" in text
    assert "before start_date" in text
    assert "'next week' isn't a date" in text
    assert "manager_id E99" in text
    assert "employee_id 'bad id!'" in text


@pytest.mark.parametrize("name", [
    "Robert'); DROP TABLE", "Ann`whoami`", "Jo$(id)", "Eve\nroot", "Al,ice", "Max [E1]", "",
])
def test_hostile_or_broken_names_are_refused(name):
    with pytest.raises(RosterError):
        roster(f"E1,{name},Smith,IT,Tech,2026-01-01,,")


@pytest.mark.parametrize("name", ["O'Brien", "Wanjikũ", "Jean-Paul", "Ng\u2019ang\u2019a", "St. John"])
def test_real_names_with_punctuation_are_accepted(name):
    assert roster(f"E1,{name},Smith,IT,Tech,2026-01-01,,")[0].first_name == name


def test_missing_columns():
    with pytest.raises(RosterError, match="1 problem") as err:
        parse_roster("employee_id,first_name\nE1,Ann\n")
    assert "last_name" in err.value.problems[0]


def test_excel_files_in_cp1252_and_with_a_bom(tmp_path):
    p = tmp_path / "staff.csv"
    p.write_bytes((HEADER + "E1,Zoë,Müller,IT,Tech,2026-01-01,,\n").encode("cp1252"))
    assert load_roster(str(p))[0].first_name == "Zoë"
    p.write_bytes(b"\xef\xbb\xbf" + (HEADER + "E1,Ann,Mwangi,IT,Tech,2026-01-01,,\n").encode())
    assert load_roster(str(p))[0].employee_id == "E1"


def test_blank_lines_are_ignored_but_an_empty_list_is_an_error():
    assert len(roster("", "E1,Ann,Mwangi,IT,Tech,2026-01-01,,", ",,,,,,,")) == 1
    with pytest.raises(RosterError) as err:
        roster()
    assert "no staff" in err.value.problems[0]


def test_usernames():
    e = roster("E1,Wanjikũ,O'Brien-Njoroge,IT,Tech,2026-01-01,,")[0]
    assert ascii_fold("Wanjikũ") == "wanjiku"
    assert base_username(e, "{first_initial}{last}") == "wobriennjoroge"
    assert base_username(e, "{first}.{last}", max_length=20) == "wanjiku.obriennjoroge"[:20]
    assert unique_username("gwanjiru", {"gwanjiru", "gwanjiru2"}) == "gwanjiru3"
    assert unique_username("abcdefghij", {"abcdefghij"}, max_length=10) == "abcdefghi2"


def test_parse_date_rejects_ambiguous_formats():
    with pytest.raises(ValueError):
        parse_date("12-01-2026")
