param([int]$ExpectedHelperPid, [ValidateSet('drill','hunt')][string]$Mode = 'drill', [switch]$ContinueDrill, [switch]$StartPreparedDrill)
$ErrorActionPreference = 'Stop'
$taskBase = Split-Path -Parent $PSScriptRoot
$taskMacro = Join-Path $taskBase 'outputs\trickster_drill_macro.py'
$taskStatus = Join-Path $taskBase 'outputs\trickster_drill_macro_status.json'
$taskResult = Join-Path $PSScriptRoot ($Mode + '-helper-reload.json')
$taskPython = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
try {
    $taskInfo = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $ExpectedHelperPid)
    if ($taskInfo.ExecutablePath -ine $taskPython -or $taskInfo.CommandLine -notmatch [regex]::Escape($taskMacro)) {
        throw 'The expected helper process was not found.'
    }
    $taskDeadline = (Get-Date).AddSeconds(35)
    do {
        $taskState = $null
        try { $taskState = Get-Content -LiteralPath $taskStatus -Encoding UTF8 -Raw | ConvertFrom-Json }
        catch { Start-Sleep -Milliseconds 70; continue }
        if ($taskState.overlay_pid -ne $ExpectedHelperPid) { throw 'The helper changed during reload.' }
        if (((Get-Date) - (Get-Item -LiteralPath $taskStatus).LastWriteTime).TotalSeconds -gt 3) {
            throw 'The helper status is stale.'
        }
        $taskSafe = -not $taskState.mouse_held -and (-not $taskState.running -or (
            $taskState.phase -eq 0 -and $taskState.actor_phase -eq 0 -and -not $taskState.collecting -and -not $taskState.drill_defending
        ))
        if ($taskSafe) { break }
        Start-Sleep -Milliseconds 70
    } while ((Get-Date) -lt $taskDeadline)
    if (-not $taskSafe) { throw 'No idle interval was available for reload.' }
    $taskProcess = Get-Process -Id $ExpectedHelperPid
    if ($taskProcess.CloseMainWindow()) {
        Wait-Process -Id $ExpectedHelperPid -Timeout 4 -ErrorAction SilentlyContinue
    }
    if (Get-Process -Id $ExpectedHelperPid -ErrorAction SilentlyContinue) {
        $taskLatest = Get-Content -LiteralPath $taskStatus -Encoding UTF8 -Raw | ConvertFrom-Json
        if ($taskLatest.overlay_pid -ne $ExpectedHelperPid -or $taskLatest.running -or $taskLatest.mouse_held) {
            throw 'The helper did not stop and is not paused.'
        }
        Stop-Process -Id $ExpectedHelperPid
        Wait-Process -Id $ExpectedHelperPid -Timeout 4 -ErrorAction SilentlyContinue
    }
    $taskArgs = '"' + $taskMacro + '"'
    if ($Mode -eq 'drill') { $taskArgs += ' --drill' }
    if (($ContinueDrill -or $StartPreparedDrill) -and $Mode -eq 'drill' -and $taskState.mode -eq 'drill' -and -not $taskState.trial_limit) {
        $taskFinal = Get-Content -LiteralPath $taskStatus -Encoding UTF8 -Raw | ConvertFrom-Json
        $fresh = $StartPreparedDrill -and -not $taskFinal.running -and -not $taskFinal.last_stop -and $taskFinal.attempts -eq 0 -and $taskFinal.message.StartsWith('준비 완료')
        if ($taskFinal.overlay_pid -eq $ExpectedHelperPid -and -not $taskFinal.trial_limit -and (($taskFinal.running -and $taskState.running) -or $fresh)) {
            $taskArgs += ' --continue-drill'
        }
    }
    if ($taskState.keymap_enabled) { $taskArgs += ' --keys-on' }
    $taskNew = Start-Process -FilePath $taskPython -WindowStyle Hidden -ArgumentList $taskArgs -PassThru
    @{ok=$true;pid=$taskNew.Id} | ConvertTo-Json | Set-Content -LiteralPath $taskResult -Encoding UTF8
} catch {
    @{ok=$false;error=$_.Exception.Message} | ConvertTo-Json | Set-Content -LiteralPath $taskResult -Encoding UTF8
}
