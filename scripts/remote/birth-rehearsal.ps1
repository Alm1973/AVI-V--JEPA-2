<#
  Rehearses birth.ps1 on throwaway folders: no real home, task or process is touched.
  Prints PASS or FAIL for what should be true afterwards.
#>
$ErrorActionPreference = "Continue"
$t = Join-Path $env:TEMP "avi-birth-rehearsal"
Remove-Item $t -Recurse -Force -ErrorAction SilentlyContinue
$dest = "$t\home"; $seed = "$t\seed"; $remote = "$t\remote"
New-Item -ItemType Directory -Force -Path "$dest\python", "$dest\connectors", "$dest\skills\moon", "$seed\connectors", "$remote" | Out-Null
Set-Content "$dest\python\python.exe" "keep me"
Set-Content "$dest\mind.db" "what it learned in development"
Set-Content "$dest\mind.py" "old code"
Set-Content "$dest\skills\moon\skill.py" "a dev skill"
Set-Content "$dest\connectors\vault.json" "{}"
Set-Content "$seed\mind.py" "new code"
Set-Content "$seed\connectors\__init__.py" ""
& git init --bare "$remote\avi-home.git" 2>&1 | Out-Null
$before = Get-Date
& powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\avi-remote\birth.ps1" -Dest $dest -Seed $seed -Remote $remote -Rehearsal
function Check($name, $ok) { if ($ok) { "PASS  $name" } else { "FAIL  $name" } }
$aside = Get-ChildItem $remote -Directory -Filter "home-dev-*" | Select-Object -First 1
Check "development memory is gone from its home" (-not (Test-Path "$dest\mind.db"))
Check "and kept aside" ($aside -and (Test-Path "$($aside.FullName)\mind.db"))
Check "dev skills are gone from its home" (-not (Test-Path "$dest\skills\moon"))
Check "its Python stayed" (Test-Path "$dest\python\python.exe")
Check "the new seed is planted" ((Get-Content "$dest\mind.py") -eq "new code")
Check "its email login stayed" (Test-Path "$dest\connectors\vault.json")
$tag = & git -c safe.directory=* --git-dir="$remote\avi-home.git" tag 2>&1
Check "the born version is what a rollback goes to" ($tag -match "last-good")
$tracked = & git -c safe.directory=* --git-dir="$remote\avi-home.git" ls-tree -r --name-only last-good 2>&1
Check "the seed is in its history" ($tracked -match "mind.py")
Remove-Item $t -Recurse -Force -ErrorAction SilentlyContinue
exit 0
