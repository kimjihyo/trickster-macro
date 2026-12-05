$taskPython = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
$taskMacro = Join-Path $PSScriptRoot 'trickster_drill_macro.py'
Start-Process -FilePath $taskPython -Verb RunAs -ArgumentList ('"' + $taskMacro + '"') -ErrorAction Stop
