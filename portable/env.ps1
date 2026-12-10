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
$paths = @("$Root\runtime\ollama", "$Root\runtime\node", "$Root\runtime\openclaw", "$Root\runtime\python", "$App\bin") | Where-Object { Test-Path $_ }
$env:PATH = (($paths -join ";") + ";" + $env:PATH)
$script:Py = Join-Path $Root "runtime\python\python.exe"
if (-not (Test-Path $Py)) { $script:Py = (Get-Command python -ErrorAction SilentlyContinue).Source }
New-Item -ItemType Directory -Force -Path "$Root\data\logs", "$Root\data\run" | Out-Null
