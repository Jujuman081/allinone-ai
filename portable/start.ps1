# Portable launcher (Windows 10/11): local model server + OpenClaw gateway (if installed) + AIO Hub UI.
$ErrorActionPreference = "Continue"
. (Join-Path $PSScriptRoot "env.ps1")
$Run = "$Root\data\run"; $Log = "$Root\data\logs"
function Test-Up($u) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 $u | Out-Null; $true } catch { [bool]$_.Exception.Response } }
function Start-Svc($name, $exe, $argList) {
  $pf = "$Run\$name.pid"
  if ((Test-Path $pf) -and (Get-Process -Id (Get-Content $pf) -ErrorAction SilentlyContinue)) { Write-Host "  $name already running"; return }
  $p = Start-Process -FilePath $exe -ArgumentList $argList -WindowStyle Hidden -PassThru `
       -RedirectStandardOutput "$Log\$name.log" -RedirectStandardError "$Log\$name.err.log"
  Set-Content -Path $pf -Value $p.Id; Write-Host "  started $name"
}
Write-Host "AIO Hub portable - root: $Root"
$oll = Join-Path $Root "runtime\ollama\ollama.exe"
if (Test-Path $oll) {
  if (-not (Test-Up "http://$($env:OLLAMA_HOST)/api/version")) { Start-Svc "ollama" $oll @("serve") }
  for ($i = 0; $i -lt 30 -and -not (Test-Up "http://$($env:OLLAMA_HOST)/api/version"); $i++) { Start-Sleep 1 }
} else { Write-Host "  (no local runtime found - API mode only)" }
$oc = Join-Path $Root "runtime\openclaw\openclaw.cmd"
if ((Test-Path $oc) -and (Test-Path "$($env:OPENCLAW_STATE_DIR)\openclaw.json")) {
  Start-Svc "openclaw" "cmd.exe" @("/c", "`"$oc`"", "gateway", "run", "--bind", "loopback", "--port", $env:AIO_GATEWAY_PORT)
}
if (-not $Py) { Write-Host "Python runtime missing - re-run the installer."; Read-Host "Press Enter"; exit 1 }
Start-Svc "hub" $Py @("`"$App\hub\aio_hub.py`"", "serve", "--port", $env:AIO_HUB_PORT)
$url = "http://127.0.0.1:$($env:AIO_HUB_PORT)/"
for ($i = 0; $i -lt 20 -and -not (Test-Up "${url}health"); $i++) { Start-Sleep -Milliseconds 500 }
Write-Host "Open: $url   (stop with AIO-Stop.bat)"
if ($env:AIO_NO_BROWSER -ne "1") { Start-Process $url }
