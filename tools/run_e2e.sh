#!/bin/sh
# Runs staffctl for real against this machine's accounts, three "days" in a row,
# and checks the result after each. Needs root; CI runs it on a throwaway runner.
set -eu
cd "$(dirname "$0")/.."
P=examples/e2e/policy.toml
OUT=${OUT:-/tmp/staffctl-e2e}
mkdir -p "$OUT"
rm -f "$OUT"/audit.jsonl

echo "== day 1: three people start, one hasn't started yet"
staffctl apply examples/e2e/day1.csv --policy $P --today 2026-01-05 --yes \
  --audit-log "$OUT/audit.jsonl" --credentials-out "$OUT/passwords-day1.csv"
python3 tools/verify_e2e.py day1 "$OUT"

echo "== day 2: a rename, a move, a leaver and a starter"
staffctl apply examples/e2e/day2.csv --policy $P --today 2026-03-02 --yes \
  --audit-log "$OUT/audit.jsonl" --credentials-out "$OUT/passwords-day2.csv" --html "$OUT/day2.html"
python3 tools/verify_e2e.py day2 "$OUT"

echo "== day 3: Ben leaves; Cleo is past the retention period"
staffctl apply examples/e2e/day3.csv --policy $P --today 2026-06-15 --yes \
  --audit-log "$OUT/audit.jsonl" 2>&1 | tee "$OUT/day3-without-allow.txt"
python3 tools/verify_e2e.py day3-kept "$OUT"
staffctl apply examples/e2e/day3.csv --policy $P --today 2026-06-15 --yes --allow-delete \
  --audit-log "$OUT/audit.jsonl"
python3 tools/verify_e2e.py day3 "$OUT"

echo "== running day 3 again changes nothing"
staffctl apply examples/e2e/day3.csv --policy $P --today 2026-06-15 --yes --allow-delete \
  --audit-log "$OUT/audit.jsonl" | tee "$OUT/day3-again.txt"
grep -q "Nothing to change" "$OUT/day3-again.txt"

echo "== day 4: Ben comes back, to a different department"
staffctl apply examples/e2e/day4.csv --policy $P --today 2026-07-01 --yes \
  --audit-log "$OUT/audit.jsonl" --credentials-out "$OUT/passwords-day4.csv"
python3 tools/verify_e2e.py day4 "$OUT"
python3 tools/verify_e2e.py passwords "$OUT"
echo "end-to-end test passed"
