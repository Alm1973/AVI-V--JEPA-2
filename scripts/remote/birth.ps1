<#
  "Hey AVI, wake up." Started by the body, once, when it hears that after being marked
  ready. Sets aside everything from development, replants the seed, and restarts the
  body, which now reads and writes the live stores. Nothing is deleted.
#>
param([string]$Dest = "C:\AVI\home", [string]$Seed = "$env:USERPROFILE\avi\avi_home",
      [string]$Remote = "$env:USERPROFILE\avi-remote", [switch]$Rehearsal)
$ErrorActionPreference = "Continue"
$dest = $Dest
$aside = "$Remote\home-dev-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
$git = @("-c", "safe.directory=*", "--git-dir=$Remote\avi-home.git", "--work-tree=$dest",
         "-c", "user.name=AVI body", "-c", "user.email=body@avi.local")
if (-not $Rehearsal) {
  Start-Sleep 2
  Stop-ScheduledTask -TaskName "AVI mind" -ErrorAction SilentlyContinue
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*C:\AVI\home\mind.py*" -or $_.CommandLine -like "*dashboard.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Stop-ScheduledTask -TaskName "AVI dashboard" -ErrorAction SilentlyContinue
}
& git @git add -A 2>&1 | Out-Null
& git @git commit -m "the last of development, before birth" 2>&1 | Out-Null
New-Item -ItemType Directory -Force -Path $aside | Out-Null
Get-ChildItem $dest -Force | Where-Object { $_.Name -ne "python" } | ForEach-Object { Move-Item $_.FullName "$aside\$($_.Name)" }
robocopy $Seed $dest /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
if (Test-Path "$aside\connectors\vault.json") {
  New-Item -ItemType Directory -Force -Path "$dest\connectors" | Out-Null
  Copy-Item "$aside\connectors\vault.json" "$dest\connectors\vault.json"
}
& git @git add -A 2>&1 | Out-Null
& git @git commit -m "born" 2>&1 | Out-Null
& git @git tag -f last-good 2>&1 | Out-Null
if (-not $Rehearsal) {
  Start-ScheduledTask -TaskName "AVI dashboard"
  Start-Sleep 20
  Start-ScheduledTask -TaskName "AVI mind"
}
exit 0
