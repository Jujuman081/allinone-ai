# Portable launcher (Windows 10/11): local model server + OpenClaw gateway (if installed) + AIO Hub UI.
#   -DryRun     show what would be started (and check the files exist) without starting anything
#   -SkipCheck  skip the quick system check
[CmdletBinding(SupportsShouldProcess)]
param([switch]$DryRun, [switch]$SkipCheck)
$ErrorActionPreference = "Continue"
. (Join-Path $PSScriptRoot "env.ps1")
$Run = Join-Path $Root "data\run"; $Log = Join-Path $Root "data\logs"

function Out-Msg {
  [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive launcher output.')]
  param([string]$Text)
  Write-Host $Text
}
function Test-Up([string]$Url) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $Url | Out-Null; $true } catch { [bool]$_.Exception.Response } }
function Start-AioProcess {
  [CmdletBinding(SupportsShouldProcess)]
  param([string]$Name, [string]$Exe, [string[]]$ArgList)
  $pf = Join-Path $Run "$Name.pid"
  $running = Get-AioProcess $Name
  if ($running -and ($Expect[$Name] -contains $running.ProcessName.ToLowerInvariant())) { Out-Msg "  $Name already running"; return }
  if ($DryRun) { Out-Msg "  [dry-run] would start ${Name}: $Exe $($ArgList -join ' ')"; return }
  if ($PSCmdlet.ShouldProcess($Name, "start")) {
    $p = Start-Process -FilePath $Exe -ArgumentList $ArgList -WindowStyle Hidden -PassThru `
         -RedirectStandardOutput (Join-Path $Log "$Name.log") -RedirectStandardError (Join-Path $Log "$Name.err.log")
    Set-Content -Path $pf -Value $p.Id; Out-Msg "  started $Name"
  }
}
Out-Msg "AIO Hub portable - root: $Root"
if ($DryRun) { Out-Msg "DRY RUN: nothing will be started." }
if (-not $Py) { Out-Msg "Python runtime missing - re-run the installer."; if (-not $DryRun) { Read-Host "Press Enter" }; exit 1 }
if (-not $SkipCheck -and (Test-Path -LiteralPath $Py)) { & $Py (Join-Path $App "hub\aio_hub.py") doctor --brief }
$oll = Join-Path $Root "runtime\ollama\ollama.exe"
if (Test-Path -LiteralPath $oll) {
  if (-not (Test-Up "http://$($env:OLLAMA_HOST)/api/version")) { Start-AioProcess -Name "ollama" -Exe $oll -ArgList @("serve") }
  for ($i = 0; $i -lt 30 -and -not $DryRun -and -not (Test-Up "http://$($env:OLLAMA_HOST)/api/version"); $i++) { Start-Sleep 1 }
} else { Out-Msg "  (no local runtime found - API mode only)" }
$oc = Join-Path $Root "runtime\openclaw\openclaw.cmd"
if ((Test-Path -LiteralPath $oc) -and (Test-Path -LiteralPath (Join-Path $env:OPENCLAW_STATE_DIR "openclaw.json"))) {
  Start-AioProcess -Name "openclaw" -Exe "cmd.exe" -ArgList @("/c", "`"$oc`"", "gateway", "run", "--bind", "loopback", "--port", $env:AIO_GATEWAY_PORT)
}
Start-AioProcess -Name "hub" -Exe $Py -ArgList @("`"$(Join-Path $App 'hub\aio_hub.py')`"", "serve", "--port", $env:AIO_HUB_PORT)
$url = "http://127.0.0.1:$($env:AIO_HUB_PORT)/"
for ($i = 0; $i -lt 20 -and -not $DryRun -and -not (Test-Up "${url}health"); $i++) { Start-Sleep -Milliseconds 500 }
Out-Msg "Open: $url   (stop with AIO-Stop.bat)"
if ($env:AIO_NO_BROWSER -ne "1" -and -not $DryRun) { Start-Process $url }
