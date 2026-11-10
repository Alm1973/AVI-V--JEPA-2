#!/bin/bash
# The test suite, quietly: failures and the summary only. Exit 0 only on OK.
#   t.sh            everything        t.sh tests.test_ear   one module
cd "$(dirname "$0")/.."
out=$(mktemp)
if [ $# -gt 0 ]; then .venv/bin/python -m unittest "$@" >"$out" 2>&1
else .venv/bin/python -m unittest discover -s tests -p "test_*.py" -t . >"$out" 2>&1; fi
grep -E "^(ERROR|FAIL):|^[A-Za-z]*Error:|^Ran |^OK|^FAILED" "$out" | head -40
grep -q "^OK" "$out"; rc=$?; [ $rc -ne 0 ] && echo "(full output: $out)"; exit $rc
