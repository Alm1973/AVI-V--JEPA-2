<#
  Runs a Python file as AVI's account, through its mind's run_once folder, and prints
  what it printed. The mind has to be running. Usage: run-as-avi.ps1 <file.py> [seconds]
#>
param([string]$File, [int]$Seconds = 120)
$ErrorActionPreference = "Continue"
$dir = "C:\AVI\home\run_once"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$name = [IO.Path]::GetFileNameWithoutExtension($File)
Remove-Item "$dir\$name.out", "$dir\$name.py.done" -ErrorAction SilentlyContinue
$body = "PROFILE = r'$env:USERPROFILE'`r`n" + [IO.File]::ReadAllText($File)
[IO.File]::WriteAllText("$dir\$name.tmp", $body)
Move-Item "$dir\$name.tmp" "$dir\$name.py" -Force
$until = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt $until -and -not (Test-Path "$dir\$name.py.done")) { Start-Sleep 2 }
if (Test-Path "$dir\$name.out") { Get-Content "$dir\$name.out" } else { Write-Output "No output. Is the mind running?" }
if (-not (Test-Path "$dir\$name.py.done")) { Write-Output "Still running after $Seconds s." }
exit 0
