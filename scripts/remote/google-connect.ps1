<#
  Lets AVI read Shaurya's Gmail, Drive and Calendar (read-only). He runs this once on
  the MSI, in PowerShell as administrator, after downloading an OAuth client file from
  Google Cloud (Desktop app). A browser opens and he signs in; nothing here sees his
  password. The token is kept in C:\AVI\home\connectors, which only AVI's account and
  administrators can read.
#>
param([string]$Client = "")
$ErrorActionPreference = "Stop"
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "Open PowerShell with Run as administrator, then run this again. Only an administrator can reach AVI's folder."
}
$home_ = "C:\AVI\home"
if (-not $Client) {
  $Client = Get-ChildItem "$env:USERPROFILE\Downloads\client_secret*.json" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Client -or -not (Test-Path $Client)) {
  throw "Couldn't find the client file. Download it from Google Cloud (Credentials, OAuth client, Desktop app) into Downloads, then run this again."
}
if (-not (Test-Path "$home_\google_tool.py")) { throw "AVI's home is missing google_tool.py. Ask Claude to push the mind first." }
Write-Output "Installing Google's libraries for AVI (a minute)..."
& "$home_\python\python.exe" -m pip install --quiet --disable-pip-version-check google-api-python-client google-auth-oauthlib
if ($LASTEXITCODE -ne 0) { throw "The install failed. Paste this window to Claude." }
Write-Output "A browser will open. Sign in with your Google account and allow read-only access."
& "$home_\python\python.exe" "$home_\google_tool.py" --connect $Client --home $home_
if ($LASTEXITCODE -ne 0) { throw "Signing in didn't finish. Paste this window to Claude." }
Write-Output "Done. AVI can read your Gmail, Drive and Calendar, and nothing else in your account."
