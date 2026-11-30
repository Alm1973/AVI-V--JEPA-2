<#
  The lab's third pass (2026-11-29): E3, E1, E2, E4, then live check 3b, each started only
  between 09:00 and 18:00 (at night V's own lessons keep it quiet, which skews the runs).
  E0's second pass (2026-11-15, daytime) stands. Output: avi-remote\lab_all3.out.
#>
$py = "$env:USERPROFILE\avi\.venv-yolo\Scripts\python.exe"
$d = "$env:USERPROFILE\avi-remote"
$out = "$d\lab_all3.out"
function Daytime { $h = (Get-Date).Hour; $h -ge 9 -and $h -lt 18 }
function WaitForDay { while (-not (Daytime)) { Start-Sleep 300 } }
"waiting for daytime from $(Get-Date -Format s)" | Out-File $out -Encoding utf8
foreach ($e in "E3", "E1", "E2", "E4") {
  WaitForDay
  cmd /c "`"$py`" -u `"$d\lab\lab_run.py`" run $e >> `"$out`" 2>&1"
}
"LABDONE" | Out-File $out -Append -Encoding utf8
WaitForDay
cmd /c "`"$py`" -u `"$d\curiosity_live.py`" > `"$d\curiosity3b.out`" 2>&1"
"ALLDONE" | Out-File $out -Append -Encoding utf8
