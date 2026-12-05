# Start the helper with administrator rights (required for ReadProcessMemory).
$python = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
$launcher = Join-Path $PSScriptRoot 'helper.pyw'
Start-Process -FilePath $python -Verb RunAs -ArgumentList ('"' + $launcher + '"') -ErrorAction Stop
