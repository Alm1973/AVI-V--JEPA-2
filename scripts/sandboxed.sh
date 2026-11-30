#!/bin/bash
# Run a command over a candidate of V's code with no way out (Phase 7, 2026-11-29):
#   sandboxed.sh <tree> <command...>
# macOS sandbox-exec: no network beyond this machine's loopback; writes only inside the
# tree and the temp folders; his keys, mail, documents and Claude's settings unreadable.
# Generated code is never run with his secrets, files or network (plan.md 6.2).
set -euo pipefail
tree=$(cd "$1" && pwd -P); shift
home=$(cd ~ && pwd -P)
repo=$(cd "$(dirname "$0")/.." && pwd -P)
profile=$(mktemp -t avi-sandbox)
trap 'rm -f "$profile"' EXIT
cat >"$profile" <<EOF
(version 1)
(allow default)
(deny network-outbound (remote ip))
(allow network-outbound (remote ip "localhost:*"))
(deny network-bind (local ip "*:*"))
(allow network-bind (local ip "localhost:*"))
(deny file-write* (subpath "/Users") (subpath "/Volumes") (subpath "/Applications")
      (subpath "/Library") (subpath "/usr") (subpath "/opt") (subpath "/etc"))
(allow file-write* (subpath "$tree"))
(deny file-read* (subpath "$home/.ssh") (subpath "$home/.aws") (subpath "$home/.config")
      (subpath "$home/.claude") (subpath "$home/.netrc") (subpath "$home/Library/Keychains")
      (subpath "$home/Library/Application Support") (subpath "$home/Library/Mail")
      (subpath "$home/Library/Messages") (subpath "$home/Documents") (subpath "$home/Desktop")
      (subpath "$home/Downloads") (subpath "$home/Pictures") (subpath "$home/avi-remote")
      (literal "$repo/scripts/local.env") (literal "$tree/scripts/local.env"))
EOF
cd "$tree"
mkdir -p "$tree/.home"
# Not exec: the trap must still remove the profile afterwards.
sandbox-exec -f "$profile" env -i PATH=/usr/bin:/bin HOME="$tree/.home" TMPDIR="${TMPDIR:-/tmp}" \
    LANG=en_US.UTF-8 "$@"
