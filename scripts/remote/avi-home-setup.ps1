<#
  Gives AVI its own home. Shaurya runs this once, on the MSI, as administrator,
  after creating the account (net user avi * /add). It needs no password: the mind
  runs as a background task of that account.

  What it does, all visible below:
   - makes C:\AVI, which AVI's account owns
   - copies a Python there for it to use and change
   - shares Desktop, Documents and Downloads with it (change $Shared to adjust)
   - lets it pass through the profile folder to reach those, and nothing else
   - registers the mind's task, and turns on the check that keeps the mind's
     account away from the dashboard's camera
#>
param([string[]]$Shared = @("Desktop","Documents","Downloads"), [string]$Profile = $env:USERPROFILE)
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "Open PowerShell with Run as administrator, then run this again."
}
Get-LocalUser avi | Out-Null   # stops here if the account isn't there yet
if ((Get-LocalGroupMember Administrators | Where-Object { $_.Name -like "*\avi" })) {
  throw "The avi account is an administrator. It should be a standard account."
}
$root = "C:\AVI"
New-Item -ItemType Directory -Force -Path "$root\home" | Out-Null
Write-Output "Copying a Python for AVI (a minute or two)..."
if (-not (Test-Path "$root\home\python\python.exe")) {
  robocopy "$Profile\avi-desk\.conda312" "$root\home\python" /E /NFL /NDL /NJH /NJS /NP | Out-Null
}
icacls $root /inheritance:r /grant:r "avi:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" /T /Q | Out-Null
icacls "$Profile" /grant "avi:(X)" /Q | Out-Null          # pass through, can't list
foreach ($f in $Shared) {
  $p = Join-Path $Profile $f
  if (Test-Path $p) {
    icacls "$p" /grant "avi:(OI)(CI)M" /T /Q | Out-Null
    Write-Output "Shared with AVI: $p"
  }
}
$cmd = "/c `"`"$root\home\python\python.exe`" -u `"$root\home\mind.py`" --home `"$root\home`" >> `"$root\home\mind.log`" 2>&1`""
$act = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmd -WorkingDirectory "$root\home"
$pr  = New-ScheduledTaskPrincipal -UserId "avi" -LogonType S4U -RunLevel Limited
$st  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "AVI mind" -Action $act -Principal $pr -Settings $st -Description "AVI's mind, in its own account" -Force | Out-Null
$settings = "$Profile\avi-remote\dashboard-settings.json"
$s = if (Test-Path $settings) { Get-Content $settings -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
$s | Add-Member -Force -NotePropertyName mind_user -NotePropertyValue "avi"
$s | ConvertTo-Json | Set-Content $settings
Write-Output "Done. AVI has its home at $root."
