<#
  AIO Hub - one-command install for Windows 10/11 (four cooperating AI engines, local + API models).

  Default (installs to %LOCALAPPDATA%\AllInOneAI and adds a desktop shortcut):
    irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1 | iex

  Portable (USB drive or any folder; everything - runtime, models, memory, skills, history - stays on it):
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1))) -Portable E:\

  Options: -Model auto|1.7b|4b|8b|14b|32b|70b  -Reasoning auto|same|TAG  -Mode hybrid|local|api
           -Addons auto|none|coding,documents,vision,voice,image,browser,forex  -Vision auto|light|mid|full
           -NoOpenClaw  -NoModels  -Branch main
  The same options can be given as environment variables: AIO_PORTABLE, AIO_MODEL, AIO_REASONING, AIO_MODE.
#>
param(
  [string]$Portable = $env:AIO_PORTABLE_DIR,
  [string]$Model = $(if ($env:AIO_MODEL) { $env:AIO_MODEL } else { "auto" }),
  [string]$Reasoning = $(if ($env:AIO_REASONING) { $env:AIO_REASONING } else { "auto" }),
  [ValidateSet("hybrid", "local", "api")][string]$Mode = $(if ($env:AIO_MODE) { $env:AIO_MODE } else { "hybrid" }),
  [string]$Addons = $(if ($env:AIO_ADDONS) { $env:AIO_ADDONS } else { "auto" }),
  [string]$Vision = $(if ($env:AIO_VISION) { $env:AIO_VISION } else { "auto" }),
  [switch]$NoOpenClaw,
  [switch]$NoModels,
  [string]$Branch = "main"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"          # makes Invoke-WebRequest much faster on Windows PowerShell 5.1
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repo = "https://github.com/Jujuman081/allinone-ai"
$PyVer = "3.12.10"; $NodeVer = "v24.22.3"
function Brand {
  Write-Host ""
  Write-Host "  +----------------------------------------------------+" -ForegroundColor Magenta
  Write-Host "  |  AIO Hub v2.2  local + API AI assistant, 15 agents  |" -ForegroundColor Magenta
  Write-Host "  |  Built by  J U J U M A N   (MIT licence)            |" -ForegroundColor Cyan
  Write-Host "  +----------------------------------------------------+" -ForegroundColor Magenta
  Write-Host ""
}
Brand
function Say($m) { Write-Host "`n== $m ==" -ForegroundColor Cyan }
function Fail($m) { Write-Host "error: $m" -ForegroundColor Red; throw $m }
function Get-File($url, $out) {
  for ($i = 1; $i -le 3; $i++) {
    try { Start-BitsTransfer -Source $url -Destination $out -ErrorAction Stop; return } catch {
      try { Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $out; return } catch { Write-Host "  retry ${i}: $($_.Exception.Message)" } }
  }
  Fail "download failed: $url"
}

if ([Environment]::OSVersion.Version.Major -lt 10) { Fail "Windows 10 or newer is required" }
if (-not [Environment]::Is64BitOperatingSystem) { Fail "64-bit Windows is required" }

# ---- where ----
if ($Portable) {
  $drive = (Resolve-Path -LiteralPath $Portable -ErrorAction SilentlyContinue)
  if (-not $drive) { New-Item -ItemType Directory -Force -Path $Portable | Out-Null; $drive = Resolve-Path -LiteralPath $Portable }
  $Root = if ((Split-Path -Leaf $drive.Path) -eq "AllInOneAI") { $drive.Path } else { Join-Path $drive.Path "AllInOneAI" }
} else { $Root = Join-Path $env:LOCALAPPDATA "AllInOneAI" }
New-Item -ItemType Directory -Force -Path $Root, "$Root\runtime", "$Root\models", "$Root\data\config", "$Root\data\logs", "$Root\data\run" | Out-Null
Say "AIO Hub install -> $Root"

# FAT32 cannot store files over 4 GB (every 8B model is ~5 GB)
$letter = (Split-Path -Qualifier $Root).TrimEnd(":")
try { $vol = Get-Volume -DriveLetter $letter -ErrorAction Stop } catch { $vol = $null }
if ($vol) {
  Write-Host ("drive {0}: {1}, {2:N1} GB free" -f $letter, $vol.FileSystem, ($vol.SizeRemaining / 1GB))
  if ($vol.FileSystem -eq "FAT32" -and -not $NoModels) { Fail "Drive $letter`: is FAT32 - models over 4 GB won't fit. Reformat it as exFAT or NTFS (right-click the drive > Format), then run this again." }
  if ($vol.SizeRemaining -lt 8GB -and -not $NoModels) { Write-Host "warning: less than 8 GB free - the 8B model alone needs ~5.2 GB" -ForegroundColor Yellow }
}

# ---- app (this repo) ----
Say "App"
$tmp = Join-Path $env:TEMP ("aio-" + [guid]::NewGuid().ToString("N").Substring(0, 8)); New-Item -ItemType Directory -Path $tmp | Out-Null
Get-File "$Repo/archive/refs/heads/$Branch.zip" "$tmp\app.zip"
Expand-Archive -Path "$tmp\app.zip" -DestinationPath $tmp -Force
$src = Get-ChildItem $tmp -Directory | Select-Object -First 1
if (Test-Path "$Root\app") { Remove-Item -Recurse -Force "$Root\app" }
New-Item -ItemType Directory -Path "$Root\app" | Out-Null
foreach ($p in "hub", "portable", "scripts", "bin", "LICENSE", "README.md", "api-backend.env.example") { Copy-Item -Recurse -Force (Join-Path $src.FullName $p) "$Root\app\" }

# ---- portable Python (embeddable, stdlib only - nothing is installed system-wide) ----
$Py = "$Root\runtime\python\python.exe"
if (-not (Test-Path $Py)) {
  Say "Python $PyVer (portable)"
  Get-File "https://www.python.org/ftp/python/$PyVer/python-$PyVer-embed-amd64.zip" "$tmp\py.zip"
  Expand-Archive -Path "$tmp\py.zip" -DestinationPath "$Root\runtime\python" -Force
}
$env:AIO_ROOT = $Root
function Hub { & $Py "$Root\app\hub\aio_hub.py" @args; if ($LASTEXITCODE) { Fail "aio-hub $($args -join ' ') failed" } }

# ---- hardware -> model tier ----
$det = (& $Py "$Root\app\hub\aio_hub.py" detect --json) | ConvertFrom-Json
$gpuTxt = if ($det.gpu) { "$($det.gpu.name) $($det.gpu.vram_gib) GB" } else { "none" }
Write-Host "RAM $($det.ram_gib) GB, GPU $gpuTxt -> recommended tier $($det.tier)"
$tiers = @{ "1.7b" = "qwen3:1.7b"; "4b" = "qwen3:4b-instruct"; "8b" = "qwen3:8b-q4_K_M"; "14b" = "qwen3:14b-q4_K_M"; "32b" = "qwen3:32b-q4_K_M"; "70b" = "llama3.3:70b-instruct-q4_K_M" }
if ($Model -eq "auto") { $Model = $det.tier }
$Tag = if ($tiers.ContainsKey($Model)) { $tiers[$Model] } else { $Model }
$RTag = switch ($Reasoning) { "auto" { $det.reasoning_model } "same" { $Tag } "none" { $Tag } default { $Reasoning } }
Write-Host "brain/research/tools: $Tag   reasoning: $RTag   profile: $Mode"

# ---- Ollama runtime (portable zip, llama.cpp inside; NVIDIA CUDA included) ----
$Oll = "$Root\runtime\ollama\ollama.exe"
if (-not (Test-Path $Oll)) {
  Say "Ollama runtime (~1.7 GB download)"
  Get-File "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip" "$tmp\ollama.zip"
  Expand-Archive -Path "$tmp\ollama.zip" -DestinationPath "$Root\runtime\ollama" -Force
}

# ---- Node + OpenClaw (the brain's agent runtime) ----
$UseOC = -not $NoOpenClaw
if ($UseOC) {
  Say "Node.js $NodeVer + OpenClaw"
  if (-not (Test-Path "$Root\runtime\node\node.exe")) {
    Get-File "https://nodejs.org/dist/$NodeVer/node-$NodeVer-win-x64.zip" "$tmp\node.zip"
    Expand-Archive -Path "$tmp\node.zip" -DestinationPath "$tmp\node" -Force
    Move-Item (Get-ChildItem "$tmp\node" -Directory | Select-Object -First 1).FullName "$Root\runtime\node"
  }
  if (-not (Test-Path "$Root\runtime\openclaw\openclaw.cmd")) {
    $env:PATH = "$Root\runtime\node;$env:PATH"
    & "$Root\runtime\node\npm.cmd" install -g openclaw@latest --prefix "$Root\runtime\openclaw" --no-fund --no-audit --loglevel=error
    if ($LASTEXITCODE) { Write-Host "warning: OpenClaw install failed - the brain will use its model directly" -ForegroundColor Yellow; $UseOC = $false }
  }
}

# ---- config ----
Say "Config"
foreach ($e in "brain", "research", "tools") { Hub config "engines.$e.local_model" $Tag | Out-Null }
Hub config engines.reasoning.local_model $RTag | Out-Null
Hub config profile $Mode | Out-Null
Hub config local.base_url "http://127.0.0.1:11435" | Out-Null
if (-not (Test-Path "$Root\data\config\api.env")) { Copy-Item "$Root\app\api-backend.env.example" "$Root\data\config\api.env" }
Write-Host "Optional API key file (hybrid/API mode): $Root\data\config\api.env"

# ---- launchers ----
Set-Content -Encoding ASCII "$Root\AIO-Start.bat" "@echo off`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0app\portable\start.ps1`"`r`npause"
Set-Content -Encoding ASCII "$Root\AIO-Stop.bat" "@echo off`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0app\portable\stop.ps1`""
Copy-Item -Force "$Root\app\portable\README-PORTABLE.txt" "$Root\" -ErrorAction SilentlyContinue

# ---- models (temporary model server inside the root) ----
. "$Root\app\portable\env.ps1"
$srv = $null
try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://$($env:OLLAMA_HOST)/api/version" | Out-Null } catch {
  $srv = Start-Process -FilePath $Oll -ArgumentList "serve" -WindowStyle Hidden -PassThru -RedirectStandardOutput "$Root\data\logs\install-ollama.log" -RedirectStandardError "$Root\data\logs\install-ollama.err.log"
  Start-Sleep 5
}
try {
  if (-not $NoModels -and $Mode -ne "api") {
    Say "Models (this is the long part)"
    foreach ($m in @($Tag, $RTag) | Select-Object -Unique) {
      & $Py "$Root\app\scripts\ollama_store.py" has "$Root\models" $m
      if ($LASTEXITCODE -eq 0) { Write-Host "  $m present"; continue }
      & $Oll pull $m
      if ($LASTEXITCODE) { & $Py "$Root\app\scripts\ollama_store.py" pull "$Root\models" $m }
    }
  }
  if (-not $NoModels -and $Addons -ne "none") {
    Say "Add-on agents (optional) - sizes below, defaults picked for this PC"
    & $Py "$Root\app\hub\aio_hub.py" addons list --vision $Vision
    $names = if ($Addons -eq "auto") { @("auto") } else { $Addons -split "," }
    & $Py "$Root\app\hub\aio_hub.py" addons install @names --vision $Vision
    if ($LASTEXITCODE) { Write-Host "some add-ons failed; retry later with: aio-hub addons install <name>" -ForegroundColor Yellow }
  }
  if ($UseOC) { Say "Wiring OpenClaw to the hub"; & $Py "$Root\app\hub\aio_hub.py" setup-openclaw }
} finally { if ($srv) { Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue } }

if (-not $Portable) {
  $lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "AIO Hub.lnk"
  $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut($lnk)
  $s.TargetPath = "$Root\AIO-Start.bat"; $s.WorkingDirectory = $Root; $s.Save()
  Write-Host "Desktop shortcut: $lnk"
}
Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
Say "Done"
Write-Host "Start: double-click $Root\AIO-Start.bat  (opens http://127.0.0.1:8090/)"
Write-Host "Stop:  $Root\AIO-Stop.bat"
if ($Portable) { Write-Host "On another PC: plug in the drive and double-click AllInOneAI\AIO-Start.bat - nothing to install." }
