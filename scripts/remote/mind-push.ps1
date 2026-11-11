<#
  During development: puts the Mac's avi_home into V's home and restarts the mind,
  keeping what it learned. -Fresh also sets its memory aside. Not for after launch,
  when the home is V's own. Run by scripts/mind.sh.
#>
param([switch]$Fresh)
$ErrorActionPreference = "Continue"
$prof = $env:USERPROFILE
$dest = "C:\AVI\home"
$git = @("-c", "safe.directory=*", "--git-dir=$prof\avi-remote\avi-home.git", "--work-tree=$dest",
         "-c", "user.name=AVI body", "-c", "user.email=body@avi.local")
Stop-ScheduledTask -TaskName "AVI mind" -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like "*C:\AVI\home\mind.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& git @git add -A 2>&1 | Out-Null
& git @git commit -m "before a push from the Mac" 2>&1 | Out-Null
robocopy "$prof\avi\avi_home" $dest /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
if ($Fresh) {
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  Get-ChildItem "$dest\mind.db*" -ErrorAction SilentlyContinue | ForEach-Object {
    Move-Item $_.FullName "$prof\avi-remote\$($_.Name -replace 'mind', "mind-dev-$stamp")"
  }
  Write-Output "Set aside its memory in avi-remote."
}
& git @git add -A 2>&1 | Out-Null
& git @git commit -m "pushed from the Mac" 2>&1 | Out-Null
# Otherwise the watchdog's rollback would undo the push.
& git @git tag -f last-good 2>&1 | Out-Null
# While V is switched off (scripts/msi.sh off), a push doesn't bring its mind up.
if (Test-Path "$prof\avi-remote\v-off.json") {
  Write-Output "Pushed. V is switched off, so the mind was not started."
} else {
  Start-ScheduledTask -TaskName "AVI mind"
  Write-Output "Pushed and restarted."
}
exit 0
