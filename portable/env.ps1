# Dot-sourced by start.ps1 / stop.ps1: everything lives inside the portable root (USB drive or folder).
$script:App  = Split-Path -Parent $PSScriptRoot
$script:Root = Split-Path -Parent $App   # always the folder this copy lives in (drive letter may change)
$env:AIO_ROOT = $Root; $env:AIO_PORTABLE = "1"
$env:OLLAMA_MODELS = Join-Path $Root "models"
if (-not $env:AIO_OLLAMA_PORT) { $env:AIO_OLLAMA_PORT = "11435" }
$env:OLLAMA_HOST = "127.0.0.1:$($env:AIO_OLLAMA_PORT)"
$env:OLLAMA_MAX_LOADED_MODELS = "1"; $env:OLLAMA_NUM_PARALLEL = "1"
if (-not $env:OLLAMA_KEEP_ALIVE) { $env:OLLAMA_KEEP_ALIVE = "20m" }
$env:OPENCLAW_STATE_DIR = Join-Path $Root "data\openclaw"
if (-not $env:AIO_GATEWAY_PORT) { $env:AIO_GATEWAY_PORT = "18790" }
if (-not $env:AIO_HUB_PORT) { $env:AIO_HUB_PORT = "8090" }
$env:OLLAMA_API_KEY = "ollama-local"
$pathSep = [IO.Path]::PathSeparator
$paths = @("runtime\ollama", "runtime\node", "runtime\openclaw", "runtime\python") | ForEach-Object { Join-Path $Root $_ }
$paths = @($paths + (Join-Path $App "bin")) | Where-Object { Test-Path -LiteralPath $_ }
$env:PATH = (($paths -join $pathSep) + $pathSep + $env:PATH)
$script:Py = Join-Path $Root "runtime\python\python.exe"
if (-not (Test-Path -LiteralPath $Py)) {
  $found = Get-Command python -ErrorAction SilentlyContinue
  $script:Py = if ($found) { $found.Source } else { $null }
}
if (-not $DryRun) { New-Item -ItemType Directory -Force -Path (Join-Path $Root "data\logs"), (Join-Path $Root "data\run") | Out-Null }
# Process names we expect behind each pid file (a stale pid file may point at an unrelated program that reused the number).
$script:Expect = @{ hub = @("python", "pythonw"); openclaw = @("cmd", "node"); ollama = @("ollama", "ollama app", "ollama_llama_server") }
function Get-AioProcess([string]$Name) {
  $pf = Join-Path $Root "data\run\$Name.pid"
  if (-not (Test-Path -LiteralPath $pf)) { return $null }
  $id = (Get-Content -LiteralPath $pf -ErrorAction SilentlyContinue | Select-Object -First 1)
  if ($id -notmatch '^\d+$') { return $null }
  Get-Process -Id ([int]$id) -ErrorAction SilentlyContinue
}
