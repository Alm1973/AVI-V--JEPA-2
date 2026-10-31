#!/usr/bin/env bash
# AVI's mind on the MSI.
#   mind.sh log [n]        what it's been doing
#   mind.sh push [--fresh] put avi_home/ in its home and restart it (--fresh: new memory)
set -uo pipefail
cd "$(dirname "$0")"
source ./common.sh
ps() {
  local enc
  enc=$(printf '%s' "\$ProgressPreference='SilentlyContinue'; $1" | iconv -t UTF-16LE | base64)
  ssh "${SSH_OPTS[@]}" "${MSI_HOST}" "powershell -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand $enc"
}
case "${1:-log}" in
  log)  ps "Get-Content C:\\AVI\\home\\mind.log -Tail ${2:-40}" ;;
  push) ./sync.sh | tail -1
        b64=$(base64 < remote/mind-push.ps1 | tr -d '\n')
        ssh "${SSH_OPTS[@]}" "${MSI_HOST}" "[IO.File]::WriteAllBytes(\"\$env:USERPROFILE\\avi-remote\\mind-push.ps1\", [Convert]::FromBase64String('$b64'))"
        flag=""; [ "${2:-}" = "--fresh" ] && flag="-Fresh"
        ps "& powershell -NoProfile -ExecutionPolicy Bypass -File \"\$env:USERPROFILE\\avi-remote\\mind-push.ps1\" $flag" ;;
  *)    echo "usage: mind.sh log [n] | push [--fresh]" >&2; exit 2 ;;
esac
