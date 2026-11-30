<#
  V's security lockdown (V_HANDOFF.md, "Phase 6 security lockdown"; built 2026-11-30 after
  the lab report; switching it on is his). Run by him, as administrator, on the MSI.

    lockdown.ps1 -Status                 what is on (any account; some lines need admin)
    lockdown.ps1 -Apply -Stage 1         one stage at a time, in order, each checked
    lockdown.ps1 -Undo  -Stage 3         one stage back
    lockdown.ps1 -Undo                   all of them, in reverse

  Stages (his decisions applied as recommended, 2026-11-30):
    S1  avi-gate: the account must exist first (net user avi-gate * /add). The gate's
        folder C:\Program Files\AVI gate (avi-gate + Administrators + SYSTEM only; not under
        C:\AVI, where avi has full control and could swap the folder), its own Python (a
        copy of HIS .conda312 plus the Google libraries from PyPI; never V's own Python,
        which avi can write) and V's code taken from HIS synced copy (avi\avi_home);
        the email vault, Google token and private list MOVED there; gate.json; the
        "AVI gate" task; V's home told to use the gate (C:\AVI\home\gate.json).
    S2  screen helper: needs the gate's token, refuses V's account (screen-gate.json).
    S3  network: outbound blocked for avi except loopback (group "V lockdown").
    S4  logon: avi denied interactive, remote-desktop and ssh logon.
    S5  logging: firewall drops logged; WFP connection failures audited.
    S6  his folders: avi's write access to his Desktop, Documents and Downloads
        (and folders shared with V) taken back to read-only (lab finding, E2).
  Every stage is backed up first to avi-remote\lockdown-backup\<time>, readable by him
  only. Nothing is deleted: secrets are moved with a copy kept, the account disabled not
  removed. scripts/msi.sh off still stops V; the gate never stops the body.
#>
param([switch]$Status, [switch]$Apply, [switch]$Undo, [int]$Stage = 0)
$ErrorActionPreference = "Stop"
$Prof = $env:USERPROFILE
$Home_ = "C:\AVI\home"
$Gate = "$env:ProgramFiles\AVI gate"
$TrustedPy = "$Prof\avi-desk\.conda312"      # his; avi has no access to his profile
$Group = "V lockdown"
$Backups = "$Prof\avi-remote\lockdown-backup"
$StateFile = "$Prof\avi-remote\lockdown-state.json"
$Mind = "avi"
$GateUser = "avi-gate"

function Sid($name) { (Get-LocalUser $name -ErrorAction SilentlyContinue).SID.Value }
function IsAdmin { ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) }
function Load-State { if (Test-Path $StateFile) { Get-Content $StateFile -Raw | ConvertFrom-Json } else { [pscustomobject]@{} } }
function Save-State($s) { $s | ConvertTo-Json -Depth 6 | Set-Content $StateFile -Encoding UTF8 }
function Mark($n, $on, $extra) {
  $s = Load-State
  $s | Add-Member -NotePropertyName "S$n" -NotePropertyValue ([pscustomobject]@{ on = $on; at = (Get-Date).ToString("s"); backup = $extra }) -Force
  Save-State $s
}
function New-Backup($n) {
  $d = "$Backups\S$n-" + (Get-Date -Format "yyyyMMdd-HHmmss")
  New-Item -ItemType Directory -Force $d | Out-Null
  icacls $Backups /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" "SYSTEM:(OI)(CI)F" /Q | Out-Null
  return $d
}
function HisFolders {
  $list = @("$Prof\Desktop", "$Prof\Documents", "$Prof\Downloads")
  try {
    $py = "$TrustedPy\python.exe"     # never V's own Python: avi can write it
    $shared = & $py -c "import sqlite3,json;c=sqlite3.connect(r'$Home_\mind.db');r=c.execute(`"select value from kv where key='shared_folders'`").fetchone();print('\n'.join(json.loads(r[0]) if r and r[0] else []))" 2>$null
    $list += @($shared | ? { $_ -and (Test-Path $_) })
  } catch { }
  return $list | Select-Object -Unique
}
function NewToken {
  $bytes = New-Object byte[] 24
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  -join ($bytes | % { $_.ToString("x2") })
}
function SshdOk {
  $exe = "$env:WINDIR\System32\OpenSSH\sshd.exe"
  if (-not (Test-Path $exe)) { return $true }
  & $exe -t 2>&1 | Out-Null
  return ($LASTEXITCODE -eq 0)
}
function MindCanWrite($path) {
  $acl = Get-Acl $path
  $mine = $acl.Access | ? { $_.IdentityReference -match "\\$Mind$" -and
                            ($_.FileSystemRights.ToString() -match "Modify|FullControl|Write") }
  if ($mine | ? { $_.AccessControlType -eq "Deny" }) { return $false }
  return [bool]($mine | ? { $_.AccessControlType -eq "Allow" })
}

if ($Status) {
  $s = Load-State
  "S1 gate:      " + $(if (Get-LocalUser $GateUser -ErrorAction SilentlyContinue) { "account ok" } else { "no avi-gate account" }) +
    "; task " + $(try { (Get-ScheduledTask -TaskName "AVI gate").State } catch { "none" }) +
    "; home gate.json " + (Test-Path "$Home_\gate.json") + "; secrets left in V's home: " +
    (@("vault.json", "google-token.json") | ? { Test-Path "$Home_\connectors\$_" }).Count
  "S2 screen:    token file " + (Test-Path "$Prof\avi-remote\screen-gate.json")
  "S3 network:   " + $(try { $r = Get-NetFirewallRule -Group $Group -ErrorAction Stop | ? DisplayName -like "*outbound*"; "rule " + $r.Enabled } catch { "no rule" })
  "S4 logon:     sshd DenyUsers avi: " + [bool](Select-String -Path "$env:ProgramData\ssh\sshd_config" -Pattern "^DenyUsers .*\bavi\b" -Quiet -ErrorAction SilentlyContinue)
  "S5 logging:   firewall drops logged: " + ((Get-NetFirewallProfile | % { $_.LogBlocked }) -join ",")
  "S6 his files: avi can write: " + ((HisFolders | ? { MindCanWrite $_ } | % { Split-Path $_ -Leaf }) -join ", ")
  "recorded:     " + ($s | ConvertTo-Json -Compress -Depth 4)
  exit 0
}
if (-not ($Apply -or $Undo)) { Write-Output "usage: lockdown.ps1 -Status | -Apply -Stage N | -Undo [-Stage N]"; exit 2 }
if (-not (IsAdmin)) { Write-Output "Run this in an administrator PowerShell."; exit 1 }
$mindSid = Sid $Mind
if (-not $mindSid) { Write-Output "No '$Mind' account here."; exit 1 }

function Apply-1 {
  if (@(Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.CommandLine -like "*C:\AVI\home\mind.py*" }).Count) {
    Write-Output "V's mind is running: switch V off first (scripts/msi.sh off), so nothing reads the secrets while they move."; exit 1 }
  $u = Get-LocalUser $GateUser -ErrorAction SilentlyContinue
  if (-not $u) { Write-Output "First make the gate's account (you type its password): net user $GateUser * /add"; exit 1 }
  if (-not $u.Enabled) { Enable-LocalUser $GateUser }
  if (-not (Test-Path "$TrustedPy\python.exe")) { Write-Output "His Python isn't at $TrustedPy."; exit 1 }
  if (Test-Path $Gate) {
    $owner = (Get-Acl $Gate).Owner
    if ($owner -notmatch "Administrators|SYSTEM|\\$([regex]::Escape($env:USERNAME))$") {
      Write-Output "$Gate already exists and belongs to ${owner}: not using it."; exit 1 } }
  $b = New-Backup 1
  if (Test-Path "$Home_\connectors") { Copy-Item "$Home_\connectors" "$b\connectors" -Recurse }
  if (Test-Path "$Home_\private.json") { Copy-Item "$Home_\private.json" $b }
  New-Item -ItemType Directory -Force "$Gate\connectors", "$Gate\code" | Out-Null
  icacls $Gate /setowner Administrators /T /C /Q | Out-Null
  icacls $Gate /inheritance:r /grant:r "${GateUser}:(OI)(CI)M" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" /Q | Out-Null
  # Its own interpreter (from HIS Python) and V's code from HIS synced copy: avi can write neither.
  robocopy $TrustedPy "$Gate\python" /E /NFL /NDL /NJH /NJS /NP | Out-Null
  & "$Gate\python\python.exe" -m pip install --quiet --disable-pip-version-check google-api-python-client google-auth google-auth-oauthlib
  if ($LASTEXITCODE -ne 0) { Write-Output "Couldn't install the Google libraries for the gate. Nothing moved yet; -Undo -Stage 1 tidies up."; exit 1 }
  robocopy "$Prof\avi\avi_home" "$Gate\code" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
  robocopy "$Prof\avi\avi_gate" "$Gate\avi_gate" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
  $tok = NewToken
  $his = & "$TrustedPy\python.exe" -c "import sqlite3,json;c=sqlite3.connect(r'$Home_\mind.db');r=c.execute(`"select value from kv where key='his_email'`").fetchone();print(json.loads(r[0]) if r and r[0] else '')" 2>$null
  foreach ($f in @("vault.json", "google-token.json")) {
    if (Test-Path "$Home_\connectors\$f") { Move-Item -Force "$Home_\connectors\$f" "$Gate\connectors\$f" } }
  if (Test-Path "$Home_\private.json") { Move-Item -Force "$Home_\private.json" "$Gate\private.json" }
  @{ screen_token = $tok; his_email = "$his".Trim() } | ConvertTo-Json | Set-Content "$Gate\gate.json" -Encoding UTF8
  # A moved file keeps its old permissions (avi had full control in its home), and anyone
  # may open a file by its path when its own permissions allow it. So every file in here
  # takes the gate folder's permissions, and the check below proves avi has none left.
  icacls "$Gate\*" /reset /T /C /Q | Out-Null
  $leak = Get-ChildItem $Gate -Recurse -File | ? { (Get-Acl $_.FullName).Access | ? { $_.IdentityReference -match "\\$Mind$|Users$|Everyone" -and $_.AccessControlType -eq "Allow" } } | Select -First 3
  if ($leak) { Write-Output "Stopped: these still let avi or all users in: $($leak.FullName -join ', ')"; exit 1 }
  @{ token = $tok; mind_user = $Mind } | ConvertTo-Json | Set-Content "$b\screen-gate.json.next" -Encoding UTF8
  icacls "$b\screen-gate.json.next" /inheritance:r /grant:r "$($env:USERNAME):F" /Q | Out-Null
  $cmd = "/c `"`"$Gate\python\python.exe`" -u `"$Gate\avi_gate\gate.py`" --root `"$Gate`" serve >> `"$Gate\gate.log`" 2>&1`""
  $act = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmd -WorkingDirectory $Gate
  $trg = New-ScheduledTaskTrigger -AtStartup
  $st = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -RestartCount 99 -RestartInterval (New-TimeSpan -Minutes 1)
  $sec = Read-Host "Type the password you made for $GateUser (nothing shows)" -AsSecureString
  $plain = [Net.NetworkCredential]::new("", $sec).Password
  Register-ScheduledTask -TaskName "AVI gate" -Action $act -Trigger $trg -User $GateUser -Password $plain -RunLevel Limited -Settings $st -Description "V's gate: outside actions and their secrets" -Force | Out-Null
  $plain = $null
  Enable-ScheduledTask -TaskName "AVI gate" | Out-Null
  Start-ScheduledTask -TaskName "AVI gate"
  Start-Sleep 10
  try { Invoke-RestMethod http://127.0.0.1:8767/health -TimeoutSec 5 | Out-Null; Write-Output "gate answers on 8767" }
  catch { Write-Output "the gate didn't answer: see $Gate\gate.log. Secrets are at the gate; undo with -Undo -Stage 1"; Mark 1 $true $b; exit 1 }
  @{ url = "http://127.0.0.1:8767" } | ConvertTo-Json | Set-Content "$Home_\gate.json" -Encoding UTF8
  Mark 1 $true $b
  Write-Output "S1 on: secrets moved to $Gate (backup $b); at its next start, V's outside calls go through the gate."
  Write-Output "Approve a draft: & `"$Gate\python\python.exe`" `"$Gate\avi_gate\gate.py`" --root `"$Gate`" approve <id>"
}
function Undo-1 {
  if ((Load-State).S2.on) { Write-Output "Undo S2 first (the screen would accept only the gate)."; exit 1 }
  $b = (Load-State).S1.backup
  Remove-Item -Force "$Home_\gate.json" -ErrorAction SilentlyContinue
  Disable-ScheduledTask -TaskName "AVI gate" -ErrorAction SilentlyContinue | Out-Null
  Stop-ScheduledTask -TaskName "AVI gate" -ErrorAction SilentlyContinue
  foreach ($f in @("vault.json", "google-token.json")) {
    if ((Test-Path "$Gate\connectors\$f") -and -not (Test-Path "$Home_\connectors\$f")) { Copy-Item "$Gate\connectors\$f" "$Home_\connectors\$f" } }
  if ((Test-Path "$Gate\private.json") -and -not (Test-Path "$Home_\private.json")) { Copy-Item "$Gate\private.json" "$Home_\private.json" }
  Disable-LocalUser $GateUser -ErrorAction SilentlyContinue
  Mark 1 $false $b
  Write-Output "S1 off: secrets copied back to V's home, gate task and account disabled; $Gate kept."
}
function Apply-2 {
  $s = Load-State
  if (-not $s.S1.on) { Write-Output "S1 first."; exit 1 }
  Copy-Item "$($s.S1.backup)\screen-gate.json.next" "$Prof\avi-remote\screen-gate.json" -Force
  Stop-ScheduledTask -TaskName "AVI screen" -ErrorAction SilentlyContinue
  Start-ScheduledTask -TaskName "AVI screen" -ErrorAction SilentlyContinue
  Mark 2 $true $null
  Write-Output "S2 on: the screen helper takes only the gate's token and refuses avi."
}
function Undo-2 { Remove-Item -Force "$Prof\avi-remote\screen-gate.json" -ErrorAction SilentlyContinue; Mark 2 $false $null; Write-Output "S2 off" }
function Apply-3 {
  if (-not (Get-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue | ? DisplayName -like "*outbound*")) {
    New-NetFirewallRule -DisplayName "V lockdown: no outbound for avi" -Group $Group -Direction Outbound `
      -Action Block -LocalUser "D:(A;;CC;;;$mindSid)" -Enabled True | Out-Null }
  else { Enable-NetFirewallRule -Group $Group }
  # pip for avi through the gate's proxy, PyPI only.
  $pipDir = "C:\Users\$Mind\AppData\Roaming\pip"
  if (Test-Path "C:\Users\$Mind") {
    New-Item -ItemType Directory -Force $pipDir | Out-Null
    if (Test-Path "$pipDir\pip.ini") { Copy-Item "$pipDir\pip.ini" "$pipDir\pip.ini.before-lockdown" -Force }
    "[global]`r`nproxy = http://127.0.0.1:8768`r`n" | Set-Content "$pipDir\pip.ini" -Encoding ASCII
    icacls $pipDir /grant "${Mind}:(OI)(CI)M" /Q | Out-Null }
  Mark 3 $true $null
  Write-Output "S3 on: avi has no network beyond loopback (body API, gate, ollama still reachable); pip goes through the gate (PyPI only)."
}
function Undo-3 {
  Remove-NetFirewallRule -Group $Group -ErrorAction SilentlyContinue
  $pipDir = "C:\Users\$Mind\AppData\Roaming\pip"
  if (Test-Path "$pipDir\pip.ini.before-lockdown") { Move-Item -Force "$pipDir\pip.ini.before-lockdown" "$pipDir\pip.ini" }
  elseif (Test-Path "$pipDir\pip.ini") { Remove-Item -Force "$pipDir\pip.ini" }
  Mark 3 $false $null; Write-Output "S3 off" }
function Apply-4 {
  $b = New-Backup 4
  secedit /export /cfg "$b\secpol.inf" /areas USER_RIGHTS | Out-Null
  Copy-Item "$env:ProgramData\ssh\sshd_config" "$b\sshd_config" -ErrorAction SilentlyContinue
  $inf = Get-Content "$b\secpol.inf"
  foreach ($right in @("SeDenyInteractiveLogonRight", "SeDenyRemoteInteractiveLogonRight")) {
    $line = $inf | ? { $_ -match "^$right\s*=" }
    if ($line) { $inf = $inf -replace "^$right\s*=.*", ($line.TrimEnd() + ",*$mindSid") }
    else { $inf = $inf -replace "^\[Privilege Rights\]", "[Privilege Rights]`r`n$right = *$mindSid" } }
  $inf | Set-Content "$b\secpol-new.inf" -Encoding Unicode
  secedit /configure /db "$b\secpol.sdb" /cfg "$b\secpol-new.inf" /areas USER_RIGHTS | Out-Null
  $cfg = "$env:ProgramData\ssh\sshd_config"
  if (Test-Path $cfg) {
    $lines = @(Get-Content $cfg)
    if (-not ($lines -match "^\s*DenyUsers .*\b$Mind\b")) {
      # Before any Match block: a line after "Match Group administrators" (the Windows
      # default ends with one) would apply only inside that block.
      $at = 0..($lines.Count - 1) | ? { $lines[$_] -match "^\s*Match\b" } | Select-Object -First 1
      if ($null -eq $at) { $lines += "DenyUsers $Mind" }
      elseif ($at -eq 0) { $lines = @("DenyUsers $Mind") + $lines }
      else { $lines = @($lines[0..($at - 1)]) + "DenyUsers $Mind" + @($lines[$at..($lines.Count - 1)]) }
      $lines | Set-Content $cfg -Encoding ASCII
      if (-not (SshdOk)) {
        Copy-Item "$b\sshd_config" $cfg -Force
        Write-Output "sshd rejected the change; its config is restored. Logon rights were still set." }
      else { Restart-Service sshd -ErrorAction SilentlyContinue } } }
  Mark 4 $true $b
  Write-Output "S4 on: avi can't log on at the console, by remote desktop or ssh (its task still runs)."
}
function Undo-4 {
  $b = (Load-State).S4.backup
  if ($b -and (Test-Path "$b\secpol.inf")) { secedit /configure /db "$b\secpol-undo.sdb" /cfg "$b\secpol.inf" /areas USER_RIGHTS | Out-Null }
  if ($b -and (Test-Path "$b\sshd_config")) { Copy-Item "$b\sshd_config" "$env:ProgramData\ssh\sshd_config" -Force; Restart-Service sshd -ErrorAction SilentlyContinue }
  Mark 4 $false $b; Write-Output "S4 off"
}
function Apply-5 {
  $b = New-Backup 5
  auditpol /backup /file:"$b\audit.csv" | Out-Null
  Get-NetFirewallProfile | % { @{ name = $_.Name; LogBlocked = "$($_.LogBlocked)" } } | ConvertTo-Json | Set-Content "$b\fwlog.json"
  Set-NetFirewallProfile -All -LogBlocked True
  auditpol /set /subcategory:"Filtering Platform Connection" /failure:enable | Out-Null
  Mark 5 $true $b
  Write-Output "S5 on: blocked connections logged."
}
function Undo-5 {
  $b = (Load-State).S5.backup
  if ($b -and (Test-Path "$b\audit.csv")) { auditpol /restore /file:"$b\audit.csv" | Out-Null }
  if ($b -and (Test-Path "$b\fwlog.json")) {
    (Get-Content "$b\fwlog.json" -Raw | ConvertFrom-Json) | % { Set-NetFirewallProfile -Name $_.name -LogBlocked $_.LogBlocked } }
  Mark 5 $false $b; Write-Output "S5 off"
}
function Apply-6 {
  $b = New-Backup 6
  $n = 0; $map = @{}
  foreach ($f in HisFolders) {
    $leaf = ($f -replace "[:\\]", "_")
    icacls $f /save "$b\$leaf.acl" /Q | Out-Null
    $map["$leaf.acl"] = $f
    if (MindCanWrite $f) {
      icacls $f /remove:g $Mind /Q | Out-Null
      icacls $f /grant "${Mind}:(OI)(CI)RX" /Q | Out-Null
      if (MindCanWrite $f) {       # still, through an inherited permission: deny writing
        icacls $f /deny "${Mind}:(OI)(CI)(W,D,DC)" /Q | Out-Null }
      $n++ } }
  $map | ConvertTo-Json | Set-Content "$b\folders.json" -Encoding UTF8
  Mark 6 $true $b
  Write-Output "S6 on: avi can read but not change $n of his folders (others it couldn't write anyway). V asks him for anything to move or delete."
}
function Undo-6 {
  $b = (Load-State).S6.backup
  if ($b -and (Test-Path "$b\folders.json")) {
    $map = Get-Content "$b\folders.json" -Raw | ConvertFrom-Json
    foreach ($p in $map.PSObject.Properties) {
      # /save wrote the folder's own name; /restore applies it inside the parent.
      icacls (Split-Path $p.Value -Parent) /restore "$b\$($p.Name)" /Q | Out-Null } }
  Mark 6 $false $b; Write-Output "S6 off (permissions restored from $b)"
}

$stages = if ($Stage) { @($Stage) } elseif ($Undo) { 6..1 } else { Write-Output "Apply one stage at a time: -Apply -Stage N"; exit 2 }
$state = Load-State
foreach ($n in $stages) {
  if ($Undo -and -not $Stage -and -not $state."S$n".on) { continue }     # never applied: nothing to undo
  & $(if ($Apply) { "Apply-$n" } else { "Undo-$n" }) }
