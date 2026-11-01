<#
  Keeps the camera and microphone away from AVI's account, so frames and raw audio
  stay with the body. Shaurya runs this once, on the MSI, as administrator.

  It turns off "let desktop apps use the camera/microphone" for the avi account only,
  and takes away that account's right to turn them back on. Nothing changes for his
  account or the dashboard. Run wall-check afterwards to confirm it held.
#>
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "Open PowerShell with Run as administrator, then run this again."
}
$sid = (Get-LocalUser avi).SID.Value
$hive = "Registry::HKEY_USERS\$sid"
$loaded = Test-Path $hive
if (-not $loaded) {
  $ErrorActionPreference = "Continue"
  & reg load "HKU\$sid" "C:\Users\avi\NTUSER.DAT" 2>&1 | Out-Null
  $ErrorActionPreference = "Stop"
}
if (-not (Test-Path $hive)) { throw "Couldn't open the avi account's settings. Is its mind running?" }
$store = "$hive\SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
foreach ($device in "webcam", "microphone") {
  foreach ($key in "$store\$device", "$store\$device\NonPackaged") {
    if (-not (Test-Path $key)) { New-Item -Path $key -Force | Out-Null }
    Set-ItemProperty -Path $key -Name "Value" -Value "Deny" -Type String
    $acl = Get-Acl $key
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @($acl.Access)) { [void]$acl.RemoveAccessRule($rule) }
    foreach ($who in "SYSTEM", "Administrators") {
      $acl.AddAccessRule((New-Object Security.AccessControl.RegistryAccessRule($who, "FullControl", "ContainerInherit", "None", "Allow")))
    }
    $acl.AddAccessRule((New-Object Security.AccessControl.RegistryAccessRule("avi", "ReadKey", "ContainerInherit", "None", "Allow")))
    Set-Acl -Path $key -AclObject $acl
  }
}
if (-not $loaded) {
  [gc]::Collect()
  $ErrorActionPreference = "Continue"
  & reg unload "HKU\$sid" 2>&1 | Out-Null
}
Write-Output "Done. AVI's account can no longer turn on the camera or microphone."
