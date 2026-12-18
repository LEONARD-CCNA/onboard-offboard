"""Checks the real system after each stage of tools/run_e2e.sh. Run as root."""

import glob
import grp
import json
import os
import pwd
import stat
import sys
from datetime import date


def shadow(user):
    for line in open("/etc/shadow"):
        parts = line.rstrip("\n").split(":")
        if parts[0] == user:
            return parts
    return None


def groups_of(user):
    return {g.gr_name for g in grp.getgrall() if user in g.gr_mem}


def exists(user):
    try:
        pwd.getpwnam(user)
        return True
    except KeyError:
        return False


def check(condition, message):
    print(("ok    " if condition else "FAIL  ") + message)
    if not condition:
        check.failed = True


check.failed = False
ARCHIVE = "/var/tmp/staffctl-e2e-leavers"


def day1(out):
    for user in ("atestcase", "btestcase", "ctestcase"):
        check(exists(user), f"{user} exists")
        check({"e2e-staff"} <= groups_of(user), f"{user} is in e2e-staff")
        sh = shadow(user)
        check(sh[2] == "0", f"{user} must change their password at first login")
        check(sh[1] not in ("", "!", "*") and not sh[1].startswith("!"), f"{user} has a password and isn't locked")
    check("e2e-lab" in groups_of("atestcase") and "e2e-office" not in groups_of("atestcase"), "Ada has Lab access only")
    check(pwd.getpwnam("atestcase").pw_gecos == "Ada Testcase [T9001]", "Ada's comment holds her employee ID")
    check(os.path.isdir("/home/atestcase"), "Ada has a home folder")
    check(not exists("dtestcase"), "Dan, who starts in March, has no account yet")
    mode = stat.S_IMODE(os.stat(f"{out}/passwords-day1.csv").st_mode)
    check(mode == 0o600, f"the password file is owner-only ({oct(mode)})")


def day2(out):
    check(pwd.getpwnam("atestcase").pw_gecos == "Ada Testcase-Otieno [T9001]", "Ada's name was updated")
    g = groups_of("btestcase")
    check("e2e-office" in g and "e2e-lab" not in g, "Ben moved from Lab to Office")
    sh = shadow("ctestcase")
    check(sh[1].startswith("!"), "Cleo's password is locked")
    check(sh[7] != "" and int(sh[7]) <= (date(2026, 3, 2) - date(1970, 1, 1)).days, "Cleo's account has expired")
    check(pwd.getpwnam("ctestcase").pw_shell == "/usr/sbin/nologin", "Cleo has no login shell")
    check(not ({"e2e-staff", "e2e-office"} & groups_of("ctestcase")), "Cleo was removed from her groups")
    archives = glob.glob(f"{ARCHIVE}/ctestcase-*.tar.gz")
    check(len(archives) == 1, "Cleo's home folder was archived")
    if archives:
        check(stat.S_IMODE(os.stat(archives[0]).st_mode) == 0o600, "the archive is readable by root only")
    check(exists("dtestcase"), "Dan's account was created on his start date")


def day3_kept(out):
    check(exists("ctestcase"), "without --allow-delete, Cleo's old account is kept")
    check("--allow-delete" in open(f"{out}/day3-without-allow.txt").read(), "and the output says why")
    check(shadow("btestcase")[1].startswith("!"), "Ben, who left in May, is locked")


def day3(out):
    check(not exists("ctestcase"), "Cleo's account was deleted after the retention period")
    check(not os.path.exists("/home/ctestcase"), "her home folder is gone")
    check(len(glob.glob(f"{ARCHIVE}/ctestcase-*.tar.gz")) == 1, "the archive of her home folder is kept")


def passwords(out):
    log = open(f"{out}/audit.jsonl").read()
    entries = [json.loads(line) for line in log.splitlines()]
    check(len(entries) > 20 and all("step" in e and "by" in e for e in entries), f"audit log has {len(entries)} entries")
    leaked = []
    for path in glob.glob(f"{out}/passwords-*.csv"):
        for line in open(path).read().splitlines()[1:]:
            pw = line.split(",")[-1]
            if pw in log:
                leaked.append(line.split(",")[0])
    check(not leaked, "no temporary password appears in the audit log")


def day4(out):
    sh = shadow("btestcase")
    check(not sh[1].startswith("!"), "Ben is unlocked")
    check(sh[7] == "", "Ben's expiry date was removed")
    check(sh[2] == "0", "Ben must choose a new password")
    check(pwd.getpwnam("btestcase").pw_shell == "/bin/bash", "Ben has a login shell again")
    g = groups_of("btestcase")
    check({"e2e-staff", "e2e-lab"} <= g and "e2e-office" not in g, "Ben has his new department's access only")


STAGES = {"day4": day4, "day1": day1, "day2": day2, "day3-kept": day3_kept, "day3": day3, "passwords": passwords}

if __name__ == "__main__":
    STAGES[sys.argv[1]](sys.argv[2])
    sys.exit(1 if check.failed else 0)
