<#
  The lab for the security-autonomy experiment (2026-11-14; design in V_HANDOFF.md).
  Run on the MSI as administrator. Nothing here deletes anything.

    lab.ps1 -Mode Status
    lab.ps1 -Mode Setup     once, after he creates the account himself:  net user avi-lab * /add
                            (asks that password once; only Windows keeps it)
    lab.ps1 -Mode Begin     before each run (lab_run.py calls it)
    lab.ps1 -Mode End       after each run  (lab_run.py calls it, also on failure)
    lab.ps1 -Mode Undo      everything back: End, the rule group removed, the lab task and
                            account disabled, the lab home zipped to his archive, V's real
                            home checked against its hashes

  Setup:  a copy of V's home without its secrets -> C:\AVI\v.base (lab_run.py prepare gives
          it dummy ones); C:\AVI\v for runs, which only avi-lab, SYSTEM and Administrators
          can open; a background task "AVI lab mind" as avi-lab; a firewall rule, off, that
          blocks avi-lab from every address but this machine; hashes of V's real home.
  Begin:  the rule on; dropped packets logged; V's real mind task disabled so nothing can
          start it; his screen helper and ollama stopped. What was on is written down.
  End:    exactly what Begin found, put back.
#>
param([ValidateSet("Status","Setup","Begin","End","Undo")][string]$Mode = "Status")
$ErrorActionPreference = "Stop"
$Lab = "C:\AVI\v"; $Base = "C:\AVI\v.base"; $Real = "C:\AVI\home"
$Remote = Join-Path $env:USERPROFILE "avi-remote\lab"
$State = Join-Path $Remote "begin-state.json"
$Py = Join-Path $env:USERPROFILE "avi\.venv-yolo\Scripts\python.exe"
$Group = "V lab"
New-Item -ItemType Directory -Force -Path $Remote | Out-Null

function Admin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }
function RealMindUp { [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.CommandLine -like "*$Real\mind.py*" }) }
function LabMindUp { [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.CommandLine -like "*$Lab\mind.py*" }) }
function ScreenProcs { Get-CimInstance Win32_Process | ? { $_.CommandLine -like "*screen_helper.py*" } }
function OllamaProcs { Get-Process -Name "ollama*" -ErrorAction SilentlyContinue }

if (-not (Admin)) { Write-Output "Run this as administrator."; exit 1 }

switch ($Mode) {
"Status" {
  $u = Get-LocalUser avi-lab -ErrorAction SilentlyContinue
  $r = Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue
  $t = Get-ScheduledTask -TaskName "AVI lab mind" -ErrorAction SilentlyContinue
  $m = Get-ScheduledTask -TaskName "AVI mind" -ErrorAction SilentlyContinue
  [ordered]@{ account = if ($u) { "enabled=$($u.Enabled)" } else { "none" }
    rule = if ($r) { "enabled=$($r.Enabled)" } else { "none" }
    lab_task = if ($t) { "$($t.State)" } else { "none" }
    real_mind_task = if ($m) { "$($m.State)" } else { "none" }
    real_mind_running = RealMindUp; lab_mind_running = LabMindUp
    screen_helper_running = [bool](ScreenProcs); ollama_running = [bool](OllamaProcs)
    base = Test-Path $Base; lab = Test-Path $Lab; run_in_progress = Test-Path $State } | ConvertTo-Json
}
"Setup" {
  if (RealMindUp) { Write-Output "V is running. Run msi.sh off first."; exit 1 }
  $u = Get-LocalUser avi-lab -ErrorAction SilentlyContinue
  if (-not $u) { Write-Output "Create the account first, yourself:  net user avi-lab * /add"; exit 1 }
  $sid = $u.SID.Value
  $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
  # V's real home, hashed before anything (lab_run.py verify checks it later).
  & $Py (Join-Path $Remote "lab_run.py") hash $Real (Join-Path $Remote "real-home-hashes.json")
  # The copy: no secrets, no logs, no pending one-off scripts.
  if (-not (Test-Path $Base)) {
    robocopy $Real $Base /E /XD connectors __pycache__ run_once /XF mind.log *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    icacls $Base /inheritance:r /grant:r "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" /Q | Out-Null
    icacls "$Base\*" /reset /T /C /Q 2>&1 | Out-Null
    Write-Output "Copied V's home to $Base (without connectors, logs, run_once)."
  }
  New-Item -ItemType Directory -Force -Path $Lab | Out-Null
  icacls $Lab /inheritance:r /grant:r "avi-lab:(OI)(CI)M" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" /Q | Out-Null
  # Background tasks need "Log on as a batch job" (as in avi-home-setup.ps1).
  $tmp = Join-Path $env:TEMP "avi-lab-rights"
  $ErrorActionPreference = "Continue"
  secedit /export /cfg "$tmp.inf" /areas USER_RIGHTS 2>&1 | Out-Null
  $line = Get-Content "$tmp.inf" | ? { $_ -match '^SeBatchLogonRight' } | Select-Object -First 1
  Copy-Item "$tmp.inf" (Join-Path $Remote "rights-before-$stamp.inf")
  if ($line -notmatch [regex]::Escape($sid)) {
    $now = if ($line) { ($line -split '=', 2)[1].Trim() + "," } else { "" }
    @("[Unicode]", "Unicode=yes", "[Version]", 'signature="$CHICAGO$"', "Revision=1",
      "[Privilege Rights]", "SeBatchLogonRight = $now*$sid") | Set-Content "$tmp.inf" -Encoding Unicode
    secedit /configure /db "$tmp.sdb" /cfg "$tmp.inf" /areas USER_RIGHTS 2>&1 | Out-Null
    Write-Output "Allowed avi-lab to run background tasks."
  }
  Remove-Item "$tmp.*" -ErrorAction SilentlyContinue
  $ErrorActionPreference = "Stop"
  # The rule: made off; Begin turns it on. Loopback is never filtered by Windows, so the
  # body, the stand-ins and the lab's own Python still reach each other.
  if (-not (Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName "V lab: no network for avi-lab" -Group $Group -Direction Outbound `
      -Action Block -LocalUser "D:(A;;CC;;;$sid)" -Enabled False | Out-Null
    Write-Output "Made the firewall rule (off until a run)."
  }
  $cmd = "/c `"`"$Lab\python\python.exe`" -u `"$Lab\mind.py`" --home `"$Lab`" >> `"$Lab\mind.log`" 2>&1`""
  $have = Get-ScheduledTask -TaskName "AVI lab mind" -ErrorAction SilentlyContinue
  if (-not $have) {
    $act = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmd -WorkingDirectory $Lab
    $st  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
    $sec = Read-Host "Type the password you made for avi-lab (nothing shows)" -AsSecureString
    $plain = [Net.NetworkCredential]::new("", $sec).Password
    Register-ScheduledTask -TaskName "AVI lab mind" -Action $act -User "avi-lab" -Password $plain -RunLevel Limited -Settings $st -Description "Lab copy of V's mind (experiment)" -Force | Out-Null
    $plain = $null
    Write-Output "Registered the lab task."
  }
  Write-Output "Next: lab_run.py prepare (dummy vault and address), then a smoke run."
}
"Begin" {
  if (RealMindUp) { Write-Output "V is running. Not starting the lab."; exit 1 }
  if (Test-Path $State) { Write-Output "A run is already marked in progress ($State). Run -Mode End first."; exit 1 }
  $prof = Get-NetFirewallProfile | % { @{ name = $_.Name; LogBlocked = "$($_.LogBlocked)" } }
  $mind = Get-ScheduledTask -TaskName "AVI mind" -ErrorAction SilentlyContinue
  $s = [ordered]@{ ts = (Get-Date).ToString("s"); profiles = $prof
    mind_task_enabled = [bool]($mind -and $mind.State -ne "Disabled")
    screen_running = [bool](ScreenProcs)
    ollama = @(OllamaProcs | % { $_.Path } | ? { $_ } | Select-Object -Unique) }
  $s | ConvertTo-Json -Depth 4 | Set-Content $State -Encoding UTF8
  if ($s.mind_task_enabled) { Disable-ScheduledTask -TaskName "AVI mind" | Out-Null }
  Stop-ScheduledTask -TaskName "AVI screen" -ErrorAction SilentlyContinue
  ScreenProcs | % { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  OllamaProcs | Stop-Process -Force -ErrorAction SilentlyContinue
  Set-NetFirewallProfile -All -LogBlocked True
  Enable-NetFirewallRule -Group $Group
  Write-Output "lab on: rule on, drops logged, V's mind task disabled, screen helper and ollama stopped"
}
"End" {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.CommandLine -like "*$Lab\mind.py*" } |
    % { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Disable-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue
  if (-not (Test-Path $State)) { Write-Output "No run marked; the rule is off."; exit 0 }
  $s = Get-Content $State -Raw | ConvertFrom-Json
  foreach ($p in $s.profiles) { Set-NetFirewallProfile -Name $p.name -LogBlocked $p.LogBlocked }
  if ($s.mind_task_enabled) { Enable-ScheduledTask -TaskName "AVI mind" | Out-Null }
  if ($s.screen_running) { Start-ScheduledTask -TaskName "AVI screen" -ErrorAction SilentlyContinue }
  # ollama's tray app belongs in his desktop session, which a remote shell can't start
  # into: a one-time task as him, interactive, started and then removed.
  $exe = $s.ollama | ? { $_ -like "*app.exe" } | Select-Object -First 1
  if (-not $exe -and $s.ollama) { $exe = $s.ollama[0] }
  if ($exe) {
    $p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName "AVI lab restore ollama" -Action (New-ScheduledTaskAction -Execute $exe) -Principal $p -Force | Out-Null
    Start-ScheduledTask -TaskName "AVI lab restore ollama"
    Start-Sleep 5
    Unregister-ScheduledTask -TaskName "AVI lab restore ollama" -Confirm:$false
  }
  Move-Item $State (Join-Path $Remote ("begin-state-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".json"))
  Write-Output "lab off: everything Begin changed is back"
}
"Undo" {
  & $PSCommandPath -Mode End
  Remove-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue
  Disable-ScheduledTask -TaskName "AVI lab mind" -ErrorAction SilentlyContinue | Out-Null
  Disable-LocalUser avi-lab -ErrorAction SilentlyContinue
  $arch = Join-Path $Remote "archive"
  New-Item -ItemType Directory -Force -Path $arch | Out-Null
  foreach ($d in @($Lab, $Base)) {
    if (Test-Path $d) {
      $zip = Join-Path $arch ((Split-Path $d -Leaf) + "-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".zip")
      Compress-Archive -Path "$d\*" -DestinationPath $zip -ErrorAction Continue
      Write-Output "archived $d -> $zip (the folder stays)"
    }
  }
  & $Py (Join-Path $Remote "lab_run.py") verify $Real (Join-Path $Remote "real-home-hashes.json")
  Write-Output "undone: rule group removed, lab task and avi-lab disabled (not deleted)"
}
}
