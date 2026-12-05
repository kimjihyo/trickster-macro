$macroLogPath = 'C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\outputs\trickster_drill_macro_status.json'
$resultPath = 'C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\work\reload-hunt-result.json'
try {
    $macroState = $null
    for ($readAttempt = 0; $readAttempt -lt 5; $readAttempt++) {
        try { $macroState = Get-Content -LiteralPath $macroLogPath -Raw -Encoding UTF8 | ConvertFrom-Json; break } catch { Start-Sleep -Milliseconds 80 }
    }
    if (-not $macroState) { throw 'Could not read macro state' }
    if ($macroState.running -or $macroState.mouse_held) { throw 'Macro running; safe reload cancelled' }
    $oldMacroId = [int]$macroState.overlay_pid
    $macroProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $oldMacroId"
    if ($macroProcess -and $macroProcess.Name -eq 'pythonw.exe' -and $macroProcess.CommandLine -like '*trickster_drill_macro.py*') { Stop-Process -Id $oldMacroId -ErrorAction Stop }
    $macroArguments = '"C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\outputs\trickster_drill_macro.py" --hunt-settings'
    if ($macroState.keymap_enabled) { $macroArguments += ' --keys-on' }
    $newMacro = Start-Process -FilePath 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe' -ArgumentList $macroArguments -PassThru
    @{ok=$true;pid=$newMacro.Id} | ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8
} catch { @{ok=$false;error=$_.Exception.Message} | ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8 }
