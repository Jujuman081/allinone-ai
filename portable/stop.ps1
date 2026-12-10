. (Join-Path $PSScriptRoot "env.ps1")
foreach ($n in "hub", "openclaw", "ollama") {
  $pf = "$Root\data\run\$n.pid"
  if (Test-Path $pf) { $id = Get-Content $pf; & taskkill /PID $id /T /F 2>$null | Out-Null; Remove-Item $pf; Write-Host "stopped $n" }
}
