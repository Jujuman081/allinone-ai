<#
  AIO Hub - one-command install for Windows 10/11 (cooperating AI agents, local + API models).

  Default (installs to %LOCALAPPDATA%\AllInOneAI and adds a desktop shortcut):
    irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1 | iex

  Portable (USB drive or any folder; everything - runtime, models, memory, skills, history - stays on it):
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1))) -Portable E:\

  Options: -Model auto|1.7b|4b|8b|14b|32b|70b  -Reasoning auto|same|TAG  -Mode hybrid|local|api
           -Addons auto|none|coding,documents,vision,voice,image,browser,forex,video,editor,email,meeting,scan,music  -Vision auto|light|mid|full
           -EditorSystemTools   also install LibreOffice + ImageMagick with winget for the Editor add-on (~400 MB, optional)
           -VideoTier auto|8gb|16gb|24gb|32gb|48gb+   Drama Video model tier (any tier, regardless of what this PC is detected as)
           -NoOpenClaw  -NoModels  -Branch main
           -DryRun   print every step this would take (downloads, folders, files, shortcuts) and change NOTHING
  The same options can be given as environment variables: AIO_PORTABLE, AIO_MODEL, AIO_REASONING, AIO_MODE.
#>
[CmdletBinding()]
param(
  [string]$Portable = $env:AIO_PORTABLE_DIR,
  [string]$Model = $(if ($env:AIO_MODEL) { $env:AIO_MODEL } else { "auto" }),
  [string]$Reasoning = $(if ($env:AIO_REASONING) { $env:AIO_REASONING } else { "auto" }),
  [ValidateSet("hybrid", "local", "api")][string]$Mode = $(if ($env:AIO_MODE) { $env:AIO_MODE } else { "hybrid" }),
  [string]$Addons = $(if ($env:AIO_ADDONS) { $env:AIO_ADDONS } else { "auto" }),
  [string]$Vision = $(if ($env:AIO_VISION) { $env:AIO_VISION } else { "auto" }),
  [ValidateSet("auto", "8gb", "16gb", "24gb", "32gb", "48gb+")][string]$VideoTier = $(if ($env:AIO_VIDEO_TIER) { $env:AIO_VIDEO_TIER } else { "auto" }),
  [switch]$NoOpenClaw,
  [switch]$NoModels,
  [switch]$EditorSystemTools,
  [switch]$DryRun,
  [string]$Branch = "main"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"          # makes Invoke-WebRequest much faster on Windows PowerShell 5.1
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { Write-Verbose "TLS setting skipped: $($_.Exception.Message)" }
$Repo = "https://github.com/Jujuman081/allinone-ai"
$PyVer = "3.12.10"; $NodeVer = "v24.22.3"
$OnWindows = ($env:OS -eq "Windows_NT")
$Sep = [IO.Path]::DirectorySeparatorChar
$script:Steps = 0

function Out-Msg {
  [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive installer: coloured console output is the point.')]
  param([string]$Text = "", [string]$Color = "")
  if ($Color) { Write-Host $Text -ForegroundColor $Color } else { Write-Host $Text }
}
function Show-Brand {
  Out-Msg ""
  Out-Msg "  +----------------------------------------------------+" Magenta
  Out-Msg "  |  AIO Hub v2.4  local + API AI assistant, 15+ agents  |" Magenta
  Out-Msg "  |  Built by  J U J U M A N   (MIT licence)            |" Cyan
  Out-Msg "  +----------------------------------------------------+" Magenta
  Out-Msg ""
}
function Write-Section([string]$Message) { Out-Msg "`n== $Message ==" Cyan }
function Exit-Install([string]$Message) { Out-Msg "error: $Message" Red; throw $Message }
# Every change to the machine goes through Invoke-Step, so -DryRun can show the plan without touching anything.
function Invoke-Step {
  param([Parameter(Mandatory)][string]$What, [Parameter(Mandatory)][scriptblock]$Action)
  if ($DryRun) { $script:Steps++; Out-Msg ("  [dry-run {0,2}] {1}" -f $script:Steps, $What) DarkYellow }
  else { . $Action }
}
function Get-RemoteFile {
  param([string]$Url, [string]$Destination)
  for ($i = 1; $i -le 3; $i++) {
    try { Start-BitsTransfer -Source $Url -Destination $Destination -ErrorAction Stop; if ((Get-Item -LiteralPath $Destination).Length -gt 0) { return } } catch {
      try { Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Destination; if ((Get-Item -LiteralPath $Destination).Length -gt 0) { return } } catch { Out-Msg "  retry ${i}: $($_.Exception.Message)" } }
  }
  Exit-Install "download failed: $Url"
}
function Invoke-Hub {
  param([Parameter(Mandatory)][string[]]$HubArgs)
  & $Py (Join-Path $Root "app\hub\aio_hub.py") @HubArgs
  if ($LASTEXITCODE) { Exit-Install "aio-hub $($HubArgs -join ' ') failed" }
}

Show-Brand
if ($DryRun) { Out-Msg "DRY RUN: nothing will be downloaded, written, installed or started. Read-only checks only.`n" Yellow }
if ($OnWindows -and [Environment]::OSVersion.Version.Major -lt 10) { Exit-Install "Windows 10 or newer is required" }
if ($OnWindows -and -not [Environment]::Is64BitOperatingSystem) { Exit-Install "64-bit Windows is required" }
if (-not $OnWindows -and -not $DryRun) { Exit-Install "install.ps1 is for Windows. On Linux/macOS use get.sh (or run this file with -DryRun to preview)." }
if (-not $OnWindows) { Out-Msg "(not Windows: previewing the plan only)" DarkGray }

# ---- where ----
$LocalApp = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { [Environment]::GetFolderPath("LocalApplicationData") }
$TempDir = if ($env:TEMP) { $env:TEMP } else { [IO.Path]::GetTempPath() }
if ($Portable) {
  $full = [IO.Path]::GetFullPath($Portable)
  $Root = if ((Split-Path -Leaf $full.TrimEnd($Sep)) -eq "AllInOneAI") { $full.TrimEnd($Sep) } else { Join-Path $full "AllInOneAI" }
} else { $Root = Join-Path $LocalApp "AllInOneAI" }
if ($Root.Length -gt 100) { Out-Msg "warning: the install path is $($Root.Length) characters long; Windows stops at 260 and add-ons need ~150. Prefer a shorter folder such as E:\AllInOneAI." Yellow }
if ($Root -match '[&^%!]') { Exit-Install "The folder name contains & ^ % or ! which break the .bat launchers. Choose another folder." }
Write-Section "AIO Hub install -> $Root"
$dirs = @("runtime", "models", "data\config", "data\logs", "data\run") | ForEach-Object { Join-Path $Root $_ }
Invoke-Step "create folders under $Root (runtime, models, data)" { New-Item -ItemType Directory -Force -Path $Root | Out-Null; foreach ($d in $dirs) { New-Item -ItemType Directory -Force -Path $d | Out-Null } }

# FAT32 cannot store files over 4 GB (every 8B model is ~5 GB)
$vol = $null
if ($OnWindows) {
  $letter = (Split-Path -Qualifier $Root).TrimEnd(":")
  try { $vol = Get-Volume -DriveLetter $letter -ErrorAction Stop } catch { $vol = $null }
}
if ($vol) {
  Out-Msg ("drive {0}: {1}, {2:N1} GB free" -f $letter, $vol.FileSystem, ($vol.SizeRemaining / 1GB))
  if ($vol.FileSystem -eq "FAT32" -and -not $NoModels) { Exit-Install "Drive ${letter}: is FAT32 - models over 4 GB won't fit. Reformat it as exFAT or NTFS (right-click the drive > Format), then run this again." }
  if ($vol.SizeRemaining -lt 8GB -and -not $NoModels) { Out-Msg "warning: less than 8 GB free - the 8B model alone needs ~5.2 GB" Yellow }
}

# ---- app (this repo) ----
Write-Section "App"
$tmp = Join-Path $TempDir ("aio-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$appDir = Join-Path $Root "app"
Invoke-Step "download $Repo/archive/refs/heads/$Branch.zip and unpack it into $appDir (replaces an older app folder; your data/models are kept)" {
  New-Item -ItemType Directory -Path $tmp | Out-Null
  Get-RemoteFile "$Repo/archive/refs/heads/$Branch.zip" (Join-Path $tmp "app.zip")
  Expand-Archive -Path (Join-Path $tmp "app.zip") -DestinationPath $tmp -Force
  $src = Get-ChildItem $tmp -Directory | Select-Object -First 1
  if (Test-Path $appDir) { Remove-Item -Recurse -Force $appDir }
  New-Item -ItemType Directory -Path $appDir | Out-Null
  foreach ($p in "hub", "portable", "scripts", "bin", "LICENSE", "README.md", "api-backend.env.example") { Copy-Item -Recurse -Force (Join-Path $src.FullName $p) "$appDir\" }
}

# ---- portable Python (embeddable, stdlib only - nothing is installed system-wide) ----
$Py = Join-Path $Root "runtime\python\python.exe"
if (-not (Test-Path -LiteralPath $Py)) {
  Write-Section "Python $PyVer (portable)"
  Invoke-Step "download python-$PyVer-embed-amd64.zip (~10 MB) from python.org into runtime\python" {
    Get-RemoteFile "https://www.python.org/ftp/python/$PyVer/python-$PyVer-embed-amd64.zip" (Join-Path $tmp "py.zip")
    Expand-Archive -Path (Join-Path $tmp "py.zip") -DestinationPath (Join-Path $Root "runtime\python") -Force
  }
}
$env:AIO_ROOT = $Root

# ---- hardware -> model tier ----
$tiers = @{ "1.7b" = "qwen3:1.7b"; "4b" = "qwen3:4b-instruct"; "8b" = "qwen3:8b-q4_K_M"; "14b" = "qwen3:14b-q4_K_M"; "32b" = "qwen3:32b-q4_K_M"; "70b" = "llama3.3:70b-instruct-q4_K_M" }
$det = $null
if (-not $DryRun) { $det = (& $Py (Join-Path $Root "app\hub\aio_hub.py") detect --json) | ConvertFrom-Json }
if ($det) {
  $gpuTxt = if ($det.gpu) { "$($det.gpu.name) $($det.gpu.vram_gib) GB" } else { "none" }
  Out-Msg "RAM $($det.ram_gib) GB, GPU $gpuTxt -> recommended tier $($det.tier)"
  if ($Model -eq "auto") { $Model = $det.tier }
  $rAuto = $det.reasoning_model
} else {
  if ($Model -eq "auto") { $Model = "8b"; Out-Msg "(dry run: hardware not probed, assuming the 8b tier)" DarkGray }
  $rAuto = "deepseek-r1:8b"
}
$Tag = if ($tiers.ContainsKey($Model)) { $tiers[$Model] } else { $Model }
$RTag = switch ($Reasoning) { "auto" { $rAuto } "same" { $Tag } "none" { $Tag } default { $Reasoning } }
Out-Msg "brain/research/tools: $Tag   reasoning: $RTag   profile: $Mode"

# ---- Ollama runtime (portable zip, llama.cpp inside; NVIDIA CUDA included) ----
$Oll = Join-Path $Root "runtime\ollama\ollama.exe"
if (-not (Test-Path -LiteralPath $Oll)) {
  Write-Section "Ollama runtime (~1.7 GB download)"
  Invoke-Step "download ollama-windows-amd64.zip (~1.7 GB) into runtime\ollama" {
    Get-RemoteFile "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip" (Join-Path $tmp "ollama.zip")
    Expand-Archive -Path (Join-Path $tmp "ollama.zip") -DestinationPath (Join-Path $Root "runtime\ollama") -Force
  }
}

# ---- Node + OpenClaw (the brain's agent runtime) ----
$UseOC = -not $NoOpenClaw
if ($UseOC) {
  Write-Section "Node.js $NodeVer + OpenClaw"
  if (-not (Test-Path -LiteralPath (Join-Path $Root "runtime\node\node.exe"))) {
    Invoke-Step "download node-$NodeVer-win-x64.zip (~35 MB) into runtime\node" {
      Get-RemoteFile "https://nodejs.org/dist/$NodeVer/node-$NodeVer-win-x64.zip" (Join-Path $tmp "node.zip")
      Expand-Archive -Path (Join-Path $tmp "node.zip") -DestinationPath (Join-Path $tmp "node") -Force
      Move-Item (Get-ChildItem (Join-Path $tmp "node") -Directory | Select-Object -First 1).FullName (Join-Path $Root "runtime\node")
    }
  }
  if (-not (Test-Path -LiteralPath (Join-Path $Root "runtime\openclaw\openclaw.cmd"))) {
    Invoke-Step "npm install -g openclaw into runtime\openclaw (falls back to the model directly if it fails)" {
      $env:PATH = "$(Join-Path $Root 'runtime\node');$env:PATH"
      & (Join-Path $Root "runtime\node\npm.cmd") install -g openclaw@latest --prefix (Join-Path $Root "runtime\openclaw") --no-fund --no-audit --loglevel=error
      if ($LASTEXITCODE) { Out-Msg "warning: OpenClaw install failed - the brain will use its model directly" Yellow; $script:UseOC = $false }
    }
  }
}

# ---- config ----
Write-Section "Config"
Invoke-Step "write settings: brain/research/tools = $Tag, reasoning = $RTag, profile = $Mode, local server http://127.0.0.1:11435" {
  foreach ($e in "brain", "research", "tools") { Invoke-Hub -HubArgs @("config", "engines.$e.local_model", $Tag) | Out-Null }
  Invoke-Hub -HubArgs @("config", "engines.reasoning.local_model", $RTag) | Out-Null
  Invoke-Hub -HubArgs @("config", "profile", $Mode) | Out-Null
  Invoke-Hub -HubArgs @("config", "local.base_url", "http://127.0.0.1:11435") | Out-Null
  $apiEnv = Join-Path $Root "data\config\api.env"
  if (-not (Test-Path -LiteralPath $apiEnv)) { Copy-Item (Join-Path $Root "app\api-backend.env.example") $apiEnv }
}
Out-Msg "Optional API key file (hybrid/API mode): $(Join-Path $Root 'data\config\api.env')"

# ---- launchers ----
Invoke-Step "write AIO-Start.bat / AIO-Stop.bat (call the system PowerShell by full path) and copy README-PORTABLE.txt" {
  $psx = '%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe'
  Set-Content -Encoding ASCII (Join-Path $Root "AIO-Start.bat") "@echo off`r`n`"$psx`" -NoProfile -ExecutionPolicy Bypass -File `"%~dp0app\portable\start.ps1`"`r`npause"
  Set-Content -Encoding ASCII (Join-Path $Root "AIO-Stop.bat") "@echo off`r`n`"$psx`" -NoProfile -ExecutionPolicy Bypass -File `"%~dp0app\portable\stop.ps1`""
  Copy-Item -Force (Join-Path $Root "app\portable\README-PORTABLE.txt") "$Root\" -ErrorAction SilentlyContinue
}

# ---- models (temporary model server inside the root) ----
if ($DryRun) {
  if (-not $NoModels -and $Mode -ne "api") { foreach ($m in @($Tag, $RTag) | Select-Object -Unique) { Invoke-Step "pull model $m (resumable; skipped when already in models\)" { } } }
  if (-not $NoModels -and $Addons -ne "none") { Invoke-Step "add-on agents: '$Addons' (sizes are listed first; resumable downloads)" { } }
  if ($UseOC) { Invoke-Step "wire OpenClaw to the hub (model + hand-off skills)" { } }
} else {
  . (Join-Path $Root "app\portable\env.ps1")
  $srv = $null
  try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://$($env:OLLAMA_HOST)/api/version" | Out-Null } catch {
    $srv = Start-Process -FilePath $Oll -ArgumentList "serve" -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $Root "data\logs\install-ollama.log") -RedirectStandardError (Join-Path $Root "data\logs\install-ollama.err.log")
    Start-Sleep 5
  }
  try {
    $hubPy = Join-Path $Root "app\hub\aio_hub.py"
    $store = Join-Path $Root "app\scripts\ollama_store.py"
    if (-not $NoModels -and $Mode -ne "api") {
      Write-Section "Models (this is the long part)"
      foreach ($m in @($Tag, $RTag) | Select-Object -Unique) {
        & $Py $store has (Join-Path $Root "models") $m
        if ($LASTEXITCODE -eq 0) { Out-Msg "  $m present"; continue }
        & $Oll pull $m
        if ($LASTEXITCODE) { & $Py $store pull (Join-Path $Root "models") $m }
      }
    }
    if (-not $NoModels -and $Addons -ne "none") {
      Write-Section "Add-on agents (optional) - sizes below, defaults picked for this PC"
      & $Py $hubPy addons list --vision $Vision
      $names = if ($Addons -eq "auto") { @("auto") } else { $Addons -split "," }
      $env:AIO_VIDEO_TIER = $VideoTier
      & $Py $hubPy addons install @names --vision $Vision
      if ($EditorSystemTools -and ($Addons -eq "auto" -or $names -contains "editor")) {
        if (Get-Command winget -ErrorAction SilentlyContinue) {
          Out-Msg "Editor: installing LibreOffice + ImageMagick with winget (optional system tools) ..." Cyan
          foreach ($id in @("TheDocumentFoundation.LibreOffice", "ImageMagick.ImageMagick")) { winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements | Out-Null }
        } else { Out-Msg "Editor: winget not found; install LibreOffice from libreoffice.org for full Office/PDF conversions" Yellow }
      }
      if ($LASTEXITCODE) { Out-Msg "some add-ons failed; retry later with: aio-hub addons install <name>" Yellow }
    }
    if ($UseOC) { Write-Section "Wiring OpenClaw to the hub"; & $Py $hubPy setup-openclaw }
  } finally { if ($srv) { Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue } }
}

if (-not $Portable) {
  $lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "AIO Hub.lnk"
  Invoke-Step "create the desktop shortcut $lnk" {
    $ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut($lnk)
    $s.TargetPath = (Join-Path $Root "AIO-Start.bat"); $s.WorkingDirectory = $Root; $s.Save()
    Out-Msg "Desktop shortcut: $lnk"
  }
}
Invoke-Step "delete the temporary download folder $tmp" { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
if (-not $DryRun) {
  Write-Section "System check"
  & $Py (Join-Path $Root "app\hub\aio_hub.py") doctor --brief
}
Write-Section "Done"
if ($DryRun) {
  Out-Msg "Dry run finished: $script:Steps step(s) would run. Nothing was changed." Yellow
} else {
  Out-Msg "Start: double-click $(Join-Path $Root 'AIO-Start.bat')  (opens http://127.0.0.1:8090/)"
  Out-Msg "Stop:  $(Join-Path $Root 'AIO-Stop.bat')"
  if ($Portable) { Out-Msg "On another PC: plug in the drive and double-click AllInOneAI\AIO-Start.bat - nothing to install." }
}
