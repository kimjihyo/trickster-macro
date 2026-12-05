$macroProcess = Get-CimInstance Win32_Process -Filter 'ProcessId = 25900'
if ($macroProcess -and $macroProcess.Name -eq 'pythonw.exe' -and $macroProcess.CommandLine -like '*trickster_drill_macro.py*') {
    Stop-Process -Id 25900 -ErrorAction Stop
}
Start-Process -FilePath 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe' -ArgumentList '"C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\outputs\trickster_drill_macro.py" --drill --keys-on'

