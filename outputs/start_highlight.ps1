$taskPython = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
$taskOverlay = Join-Path $PSScriptRoot 'trickster_highlight.py'
Start-Process -FilePath $taskPython -Verb RunAs -ArgumentList ('"' + $taskOverlay + '"') -ErrorAction Stop
