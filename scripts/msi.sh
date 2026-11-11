#!/bin/bash
# One short command for everything done on the MSI from the Mac. Output is filtered
# (no CLIXML noise, the Windows user name replaced by <user>) and kept small.
#
#   msi.sh ps '<powershell>'          run PowerShell (any quoting; sent base64-encoded)
#   msi.sh py <local.py> [args]       upload, run with V's Python (unbuffered), remove
#   msi.sh bg <local.py> <out> [args] upload and start detached; output -> avi-remote/<out>
#   msi.sh cat <name> [N]             last N lines (default all) of avi-remote/<name>
#   msi.sh wait <name> <regex> [sec]  until avi-remote/<name> matches (default 1800 s)
#   msi.sh status                     V's python processes (pid, MB, threads) and the GPU
#   msi.sh off                        stop V completely (tasks, python, samplers); verify.
#                                     Also writes the off switch (avi-remote/v-off.json):
#                                     until "on", a boot or a task start won't bring V up.
#   msi.sh on                         remove the off switch. Starts nothing.
#   msi.sh push <local> [remote-rel]  copy a file into avi-remote/
set -uo pipefail
cd "$(dirname "$0")"
SELF="$PWD/$(basename "$0")"     # "wait" calls this script again, after the cd
source ./common.sh >/dev/null 2>&1
USERNAME="${MSI_PROFILE##*\\}"

clean() { grep -v -E "CLIXML|<Objs|</Objs|^[[:space:]]*$" | sed "s/${USERNAME}/<user>/g"; }

ps() {
  local enc
  enc=$(printf '%s' "$1" | iconv -t UTF-16LE | base64 | tr -d '\n')
  ssh -n "${SSH_OPTS[@]}" "$MSI_HOST" "powershell -NoProfile -EncodedCommand $enc" 2>&1 | clean
}

push() { scp -q "${SSH_OPTS[@]}" "$1" "${MSI_HOST}:avi-remote/${2:-$(basename "$1")}"; }

V_PY='$py="$env:USERPROFILE\avi\.venv-yolo\Scripts\python.exe"; $d="$env:USERPROFILE\avi-remote";'
NOT_V='$_.CommandLine -notmatch "conda-script"'

case "${1:-}" in
  ps)   ps "$2" ;;
  push) push "$2" "${3:-}" ;;
  py)
    f="$2"; shift 2; name="_run_$(basename "$f")"; push "$f" "$name"
    ps "$V_PY & \$py -u \"\$d\\$name\" $* 2>&1; Remove-Item \"\$d\\$name\"" ;;
  bg)
    f="$2"; out="$3"; shift 3; name="$(basename "$f")"; push "$f" "$name"
    ps "$V_PY \$r=Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{CommandLine=\"cmd /c \`\"\`\"\$py\`\" -u \`\"\$d\\$name\`\" $* > \`\"\$d\\$out\`\" 2>&1\`\"\"; CurrentDirectory=\$d}; \"started pid \$(\$r.ProcessId)\"" ;;
  cat)
    if [ -n "${3:-}" ]; then ps "Get-Content \"\$env:USERPROFILE\\avi-remote\\$2\" -Tail $3 -ErrorAction SilentlyContinue"
    else ps "Get-Content \"\$env:USERPROFILE\\avi-remote\\$2\" -ErrorAction SilentlyContinue"; fi ;;
  wait)
    end=$(( $(date +%s) + ${4:-1800} ))
    until "$SELF" cat "$2" | grep -qE "$3"; do
      [ "$(date +%s)" -gt "$end" ] && { echo "timed out waiting for /$3/ in $2"; exit 1; }
      sleep 20
    done ;;
  status)
    ps "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | ? { $NOT_V } | % { \"\$(\$_.ProcessId) \$([math]::Round(\$_.PrivatePageCount/1MB))MB \$(\$_.ThreadCount)thr \$(\$_.CommandLine.Substring([math]::Max(0,\$_.CommandLine.Length-50)))\" }; \"gpu: \$(nvidia-smi --query-gpu=memory.used --format=csv,noheader)\"" ;;
  on)
    ps "Remove-Item \"\$env:USERPROFILE\\avi-remote\\v-off.json\" -ErrorAction SilentlyContinue; \"V may run again. Nothing was started: start the 'AVI watchdog' and 'AVI dashboard' tasks, or reboot.\"" ;;
  off)
    ps "Set-Content -Path \"\$env:USERPROFILE\\avi-remote\\v-off.json\" -Value ('{\"at\": ' + [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + ', \"why\": \"msi.sh off\"}'); foreach(\$t in 'AVI watchdog','AVI dashboard','AVI mind'){ Stop-ScheduledTask -TaskName \$t -ErrorAction SilentlyContinue }; Get-CimInstance Win32_Process | ? { (\$_.Name -eq 'python.exe' -and $NOT_V) -or (\$_.Name -eq 'powershell.exe' -and \$_.CommandLine -match '_sample') } | % { Stop-Process -Id \$_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep 3; \"python left: \$(@(Get-CimInstance Win32_Process -Filter \\\"Name='python.exe'\\\" | ? { $NOT_V }).Count)  gpu: \$(nvidia-smi --query-gpu=memory.used --format=csv,noheader)\"" ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
