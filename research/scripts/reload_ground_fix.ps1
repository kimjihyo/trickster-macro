param([int]$ExpectedHelperPid = 16404)
$ErrorActionPreference = 'Stop'
$taskBase = 'C:\Users\Jihyo\Documents\Codex\2026-11-21\tr'
$taskPython = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
$taskConsole = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\python.exe'
$taskMacro = Join-Path $taskBase 'outputs\trickster_drill_macro.py'
$taskStatus = Join-Path $taskBase 'outputs\trickster_drill_macro_status.json'
$taskResult = Join-Path $taskBase 'work\ground-fix-reload.json'
function Read-HelperStatus {
    for ($taskRead = 0; $taskRead -lt 20; $taskRead++) {
        try { return (Get-Content -LiteralPath $taskStatus -Encoding UTF8 -Raw | ConvertFrom-Json) }
        catch { Start-Sleep -Milliseconds 40 }
    }
    throw 'Cannot read helper status.'
}
try {
    $taskState = Read-HelperStatus
    if ($taskState.overlay_pid -ne $ExpectedHelperPid -or $taskState.running -or $taskState.mouse_held) { throw 'Helper is not the expected paused process.' }
    if (((Get-Date) - (Get-Item -LiteralPath $taskStatus).LastWriteTime).TotalSeconds -gt 10) { throw 'Helper status is stale.' }
    $taskProc = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $ExpectedHelperPid)
    if ($taskProc.ExecutablePath -ine $taskPython -or $taskProc.CommandLine -notmatch [regex]::Escape('"' + $taskMacro + '"')) { throw 'Helper command line does not match.' }
    if (-not (Test-Path -LiteralPath (Join-Path $taskBase 'work\ground-cast-stop.json'))) {
        Copy-Item -LiteralPath $taskStatus -Destination (Join-Path $taskBase 'work\ground-cast-stop.json')
    }
    & $taskConsole (Join-Path $taskBase 'work\snapshot_ground_plan.py')
    $taskState = Read-HelperStatus
    if ($taskState.overlay_pid -ne $ExpectedHelperPid -or $taskState.running -or $taskState.mouse_held) { throw 'Helper state changed; reload cancelled.' }
    Stop-Process -Id $ExpectedHelperPid -Force
    Wait-Process -Id $ExpectedHelperPid -Timeout 5 -ErrorAction SilentlyContinue
    $taskNew = Start-Process -FilePath $taskPython -WindowStyle Hidden -ArgumentList ('"' + $taskMacro + '"') -PassThru
    @{ok=$true;pid=$taskNew.Id;running=$false} | ConvertTo-Json | Set-Content -LiteralPath $taskResult -Encoding UTF8
} catch {
    @{ok=$false;error=$_.Exception.Message} | ConvertTo-Json | Set-Content -LiteralPath $taskResult -Encoding UTF8
}
