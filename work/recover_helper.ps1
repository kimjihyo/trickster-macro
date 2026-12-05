$ErrorActionPreference='Stop'
$taskBase=Split-Path $PSScriptRoot -Parent
$taskMacro=Join-Path $taskBase 'outputs/trickster_drill_macro.py'
$taskStatus=Join-Path $taskBase 'outputs/trickster_drill_macro_status.json'
$taskState=Get-Content -Raw -Encoding UTF8 -LiteralPath $taskStatus | ConvertFrom-Json
if ($taskState.running -or -not $taskState.error) { throw 'Expected stopped helper with recorded exception' }
$taskProcesses=Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -and $_.CommandLine.Contains($taskMacro) }
foreach ($taskProc in $taskProcesses) { Stop-Process -Id $taskProc.ProcessId -ErrorAction Stop }
$taskNew=Start-Process 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe' -ArgumentList ('"'+$taskMacro+'" --drill') -PassThru
@{ok=$true;pid=$taskNew.Id;mode='drill'} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $PSScriptRoot 'recover-helper-result.json') -Encoding UTF8
