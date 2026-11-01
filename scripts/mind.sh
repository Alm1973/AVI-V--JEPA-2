#!/usr/bin/env bash
# AVI's mind on the MSI.
#   mind.sh log [n]        what it's been doing
#   mind.sh push [--fresh] put avi_home/ in its home and restart it (--fresh: new memory)
#   mind.sh check F [args] run a check on the MSI, in his account
#   mind.sh as-avi F [s]   run a check as AVI's own account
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
  check) # mind.sh check <file.py> [args]: run it on the MSI in his account, no agent tools
        shift; f="$1"; shift; name=$(basename "$f")
        printf 'put "%s" "avi-remote/%s"\n' "$(cd .. && pwd)/$f" "$name" | sftp -q -b - "$MSI_HOST" >/dev/null
        ps "& \"\$env:USERPROFILE\\avi-desk\\.conda312\\python.exe\" -u \"\$env:USERPROFILE\\avi-remote\\$name\" $* 2>&1 | ForEach-Object { \"\$_\" }" ;;
  as-avi) # mind.sh as-avi <file.py> [seconds]: run it as AVI's account, through the mind
        f="$2"; name=$(basename "$f")
        printf 'put "%s" "avi-remote/%s"\nput "%s" "avi-remote/run-as-avi.ps1"\n' "$(cd .. && pwd)/$f" "$name" "$(pwd)/remote/run-as-avi.ps1" | sftp -q -b - "$MSI_HOST" >/dev/null
        ps "& powershell -NoProfile -ExecutionPolicy Bypass -File \"\$env:USERPROFILE\\avi-remote\\run-as-avi.ps1\" \"\$env:USERPROFILE\\avi-remote\\$name\" ${3:-120}" ;;
  watchdog) # the task's cmd wrapper dies alone, and its python keeps the log locked
        ps 'Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*watchdog.py*" -and $_.Name -eq "python.exe" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }; Start-Sleep 2; Start-ScheduledTask -TaskName "AVI watchdog"; Start-Sleep 5; (Get-ScheduledTask -TaskName "AVI watchdog").State' ;;
  *)    echo "usage: mind.sh log [n] | push [--fresh] | check <file> [args] | as-avi <file> [seconds] | watchdog" >&2; exit 2 ;;
esac
