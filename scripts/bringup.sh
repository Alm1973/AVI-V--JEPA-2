#!/usr/bin/env bash
# When the MSI comes back: deploy everything, check it came up right, and measure the
# real delays for the conversation sim. Moves no servo by itself.
set -uo pipefail
cd "$(dirname "$0")"
echo "== deploy"; ./sync.sh | tail -1
./mind.sh push | tail -3
./dashboard.sh restart 2>&1 | tail -2
echo "== the listening fix is there"
./mind.sh check scripts/bringup_check.py
echo "== real delays"
./mind.sh check scripts/latency_probe.py 5
