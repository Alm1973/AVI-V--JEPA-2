<#
  Gives AVI its own home. Shaurya runs this once, on the MSI, as administrator,
  after creating the account (net user avi * /add). It asks for that account's
  password once, because Windows needs it to run the mind's background task.

  What it does, all visible below:
   - makes C:\AVI, which AVI's account owns
   - copies a Python there for it to use and change
   - shares Desktop, Documents and Downloads with it (change $Shared to adjust)
   - lets it pass through the profile folder to reach those, and nothing else
   - lets that account run background tasks ("Log on as a batch job")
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
if (-not (Test-Path "$root\home\python\python.exe")) {
  Write-Output "Copying a Python for AVI (a minute or two)..."
  robocopy "$Profile\avi-desk\.conda312" "$root\home\python" /E /NFL /NDL /NJH /NJS /NP | Out-Null
}
# The rule goes on the folder alone, and everything inside inherits it. icacls drops
# (OI)(CI) grants on plain files, so /T here would leave every file with no
# permissions at all, and nobody could run them.
icacls $root /inheritance:r /grant:r "avi:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" /Q | Out-Null
Write-Output "Fixing the permissions on AVI's files (about a minute)..."
$ErrorActionPreference = "Continue"
icacls "$root\*" /reset /T /C /Q 2>&1 | Out-Null
$ErrorActionPreference = "Stop"
icacls "$Profile" /grant "avi:(X)" /Q | Out-Null          # pass through, can't list
foreach ($f in $Shared) {
  $p = Join-Path $Profile $f
  if (Test-Path $p) {
    # Documents holds old links like "My Music" that always say Access is denied.
    # They're not real folders and mustn't stop the rest. Under "Stop", PowerShell
    # 5 turns any error text from a program into a failure, even a redirected one,
    # so errors are let through for this one command, and a folder already shared
    # by an earlier run is left alone.
    if (-not ((icacls "$p") -match "\\avi:")) {
      $ErrorActionPreference = "Continue"
      icacls "$p" /grant "avi:(OI)(CI)M" /T /C /Q 2>&1 | Out-Null
      $ErrorActionPreference = "Stop"
    }
    Write-Output "Shared with AVI: $p"
  }
}
# Windows only runs a background task as an account that has "Log on as a batch
# job". Registering the task doesn't grant it, and without it the task never starts.
$sid = (Get-LocalUser avi).SID.Value
$tmp = Join-Path $env:TEMP "avi-rights"
$ErrorActionPreference = "Continue"
secedit /export /cfg "$tmp.inf" /areas USER_RIGHTS 2>&1 | Out-Null
$line = Get-Content "$tmp.inf" | Where-Object { $_ -match '^SeBatchLogonRight' } | Select-Object -First 1
# secedit may list the account by name or by SID.
if ($line -notmatch [regex]::Escape($sid) -and $line -notmatch '(=|,)\s*avi\s*(,|$)') {
  $now = if ($line) { ($line -split '=', 2)[1].Trim() + "," } else { "" }
  @("[Unicode]", "Unicode=yes", "[Version]", 'signature="$CHICAGO$"', "Revision=1",
    "[Privilege Rights]", "SeBatchLogonRight = $now*$sid") | Set-Content "$tmp.inf" -Encoding Unicode
  secedit /configure /db "$tmp.sdb" /cfg "$tmp.inf" /areas USER_RIGHTS 2>&1 | Out-Null
  Write-Output "Allowed the avi account to run background tasks."
}
Remove-Item "$tmp.*" -ErrorAction SilentlyContinue
$ErrorActionPreference = "Stop"
$cmd = "/c `"`"$root\home\python\python.exe`" -u `"$root\home\mind.py`" --home `"$root\home`" >> `"$root\home\mind.log`" 2>&1`""
$act = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmd -WorkingDirectory "$root\home"
$st  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
# Windows won't let an administrator register a passwordless (S4U) task for a
# different account: "Access is denied". So it takes the password, once, and only
# Windows keeps it. Nothing here writes it down or shows it. A task already
# registered the same way keeps working, so a rerun doesn't ask again.
$have = Get-ScheduledTask -TaskName "AVI mind" -ErrorAction SilentlyContinue
if ($have -and $have.Principal.UserId -match 'avi$' -and $have.Principal.LogonType -eq "Password" -and $have.Actions[0].Arguments -eq $cmd) {
  Write-Output "AVI's background task is already registered."
} else {
  $sec = Read-Host "Type the password you made for the avi account (nothing shows)" -AsSecureString
  $plain = [Net.NetworkCredential]::new("", $sec).Password
  Register-ScheduledTask -TaskName "AVI mind" -Action $act -User "avi" -Password $plain -RunLevel Limited -Settings $st -Description "AVI's mind, in its own account" -Force | Out-Null
  $plain = $null
  Write-Output "Registered AVI's background task."
}
$settings = "$Profile\avi-remote\dashboard-settings.json"
$s = if (Test-Path $settings) { Get-Content $settings -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
$s | Add-Member -Force -NotePropertyName mind_user -NotePropertyValue "avi"
$s | ConvertTo-Json -Depth 10 | Set-Content $settings
Start-ScheduledTask -TaskName "AVI mind"
Start-Sleep -Seconds 15
# A task that launched and died right away reads as finished, not as "never started".
if ((Get-ScheduledTask -TaskName "AVI mind").State -eq "Running") { Write-Output "AVI's mind started." }
else {
  Write-Output "AVI's task did not stay running. Paste this whole window to Claude."
  Get-Content "$root\home\mind.log" -Tail 15 -ErrorAction SilentlyContinue
}
Write-Output "Done. AVI has its home at $root."
