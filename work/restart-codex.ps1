Start-Sleep -Seconds 8
$taskAppPath = 'C:\Program Files\WindowsApps\OpenAI.Codex_26.1111.9664.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe'
Get-Process | Where-Object { $_.Path -eq $taskAppPath } | Stop-Process
Start-Sleep -Seconds 2
try {
    Start-Process -FilePath $taskAppPath -Verb RunAs -ErrorAction Stop
} catch {
    $_.Exception.Message | Set-Content -LiteralPath 'C:\Users\Jihyo\Documents\Codex\2026-11-21\tr\work\restart-error.txt'
}
