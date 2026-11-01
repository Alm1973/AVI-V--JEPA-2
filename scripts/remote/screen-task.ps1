<#
  Starts AVI's screen helper in his desktop session, now and at each logon. It runs
  without elevation, so it can't reach windows running as administrator.
#>
$ErrorActionPreference = "Continue"
$prof = $env:USERPROFILE
$python = "$prof\avi-desk\.conda312\pythonw.exe"
$script = "$prof\avi\assistant\screen_helper.py"
$me = "$env:USERDOMAIN\$env:USERNAME"
$act = New-ScheduledTaskAction -Execute $python -Argument "`"$script`"" -WorkingDirectory "$prof\avi\assistant"
$trig = New-ScheduledTaskTrigger -AtLogOn -User $me
$who = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
$st = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "AVI screen" -Action $act -Trigger $trig -Principal $who -Settings $st -Description "AVI's screen helper" -Force | Out-Null
Start-ScheduledTask -TaskName "AVI screen"
Write-Output "screen helper task registered and started"
exit 0
