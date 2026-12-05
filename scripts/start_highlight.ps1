# Start the item-detector highlight overlay with administrator rights.
$python = 'C:\Users\Jihyo\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe'
$launcher = Join-Path $PSScriptRoot 'highlight.pyw'
Start-Process -FilePath $python -Verb RunAs -ArgumentList ('"' + $launcher + '"') -ErrorAction Stop
