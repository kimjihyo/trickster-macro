$macroProcess = Get-Process -Id 15984 -ErrorAction SilentlyContinue
if ($macroProcess -and $macroProcess.ProcessName -eq 'pythonw') { Stop-Process -Id 15984 -ErrorAction Stop }
Start-Process -FilePath 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe' -ArgumentList '"C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\outputs\trickster_drill_macro.py" --keys'
