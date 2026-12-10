# Stops the portable AIO Hub processes. -DryRun lists what would be stopped.
[CmdletBinding()]
param([switch]$DryRun)
. (Join-Path $PSScriptRoot "env.ps1")
function Out-Msg {
  [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive launcher output.')]
  param([string]$Text)
  Write-Host $Text
}
# A stale pid file can point at an unrelated program that reused the number: only stop processes that look like ours (see env.ps1).
foreach ($n in "hub", "openclaw", "ollama") {
  $pf = Join-Path $Root "data\run\$n.pid"
  if (-not (Test-Path -LiteralPath $pf)) { continue }
  $proc = Get-AioProcess $n
  $id = if ($proc) { $proc.Id } else { "" }
  if ($proc -and ($Expect[$n] -contains $proc.ProcessName.ToLowerInvariant())) {
    if ($DryRun) { Out-Msg "[dry-run] would stop $n (pid $id)" } else { & taskkill /PID $id /T /F 2>$null | Out-Null; Out-Msg "stopped $n" }
  } elseif ($proc) { Out-Msg "$n pid file points at '$($proc.ProcessName)', which is not ours: leaving it alone" }
  if (-not $DryRun) { Remove-Item -LiteralPath $pf -ErrorAction SilentlyContinue }
}
