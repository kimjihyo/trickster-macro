$macroLogPath = 'C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\outputs\trickster_drill_macro_status.json'
$resultPath = 'C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\work\reload-once-result.json'
try {
    $macroState = Get-Content -LiteralPath $macroLogPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($macroState.running -or $macroState.mouse_held) { throw 'Macro is running; reload cancelled for a safe stop' }
    $oldMacroId = [int]$macroState.overlay_pid
    $macroProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $oldMacroId"
    if ($macroProcess -and $macroProcess.Name -eq 'pythonw.exe' -and $macroProcess.CommandLine -like '*trickster_drill_macro.py*') { Stop-Process -Id $oldMacroId -ErrorAction Stop }
    $macroArguments = '"C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\outputs\trickster_drill_macro.py" --drill'
    if ($macroState.keymap_enabled) { $macroArguments += ' --keys-on' }
    $newMacro = Start-Process -FilePath 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe' -ArgumentList $macroArguments -PassThru
    @{ok=$true;pid=$newMacro.Id} | ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8
} catch {
    @{ok=$false;error=$_.Exception.Message} | ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8
}

