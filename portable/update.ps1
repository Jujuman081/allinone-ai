<#
.SYNOPSIS
  Update AIO Hub's app code only. Keeps models, the portable runtimes, chats, memory and settings. Built by JUJUMAN.
.DESCRIPTION
  1. stops AIO Hub (portable\stop.ps1)   2. downloads the newest code from GitHub (zip of the branch)
  3. swaps the app folder (the old one is kept until the new one is in place)   4. starts AIO Hub again.
  -ZipPath uses a zip you already have (offline). -NoStop / -NoStart skip those steps.
#>
[CmdletBinding()]
param(
  [string]$Root,
  [string]$Branch = "main",
  [string]$ZipPath,
  [switch]$NoStop,
  [switch]$NoStart
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { Write-Verbose "TLS setting skipped: $($_.Exception.Message)" }
$Repo = "https://github.com/Jujuman081/allinone-ai"
$OnWindows = ($env:OS -eq "Windows_NT")

function Out-Msg {
  [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '', Justification = 'Interactive updater output.')]
  param([string]$Text = "", [string]$Color = "")
  if ($Color) { Write-Host $Text -ForegroundColor $Color } else { Write-Host $Text }
}
function Get-HubVersion([string]$Dir) {
  $f = Join-Path $Dir "hub\aiohub\__init__.py"
  if (Test-Path -LiteralPath $f) {
    $m = Select-String -LiteralPath $f -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value }
  }
  return "unknown"
}
function Get-AppZip([string]$Url, [string]$Dest) {
  for ($i = 1; $i -le 4; $i++) {
    try {
      Out-Msg "  downloading (try $i of 4) ..."
      Invoke-WebRequest -Uri $Url -OutFile $Dest -UseBasicParsing
      if ((Get-Item -LiteralPath $Dest).Length -gt 100000) { return }
      throw "the file is too small to be the app"
    } catch {
      Out-Msg "  failed: $($_.Exception.Message)" Yellow
      Start-Sleep -Seconds (3 * $i)
    }
  }
  throw "could not download $Url. Check your internet (try a phone hotspot) and run this again."
}

Out-Msg ""
Out-Msg "  +----------------------------------------------+" Magenta
Out-Msg "  |  AIO Hub updater  -  Built by  J U J U M A N  |" Magenta
Out-Msg "  +----------------------------------------------+" Magenta
if (-not $Root) {
  $la = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { [Environment]::GetFolderPath("LocalApplicationData") }
  $Root = Join-Path $la "AllInOneAI"
}
$appDir = Join-Path $Root "app"
if (-not (Test-Path -LiteralPath $appDir)) { throw "AIO Hub is not installed at $Root. Run Install-AIO-Hub.bat first." }
$before = Get-HubVersion $appDir
Out-Msg "Installed: v$before   ($Root)"

if (-not $NoStop) {
  $stop = Join-Path $appDir "portable\stop.ps1"
  if (Test-Path -LiteralPath $stop) {
    Out-Msg "Stopping AIO Hub ..."
    $psx = if ($OnWindows) { Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe" } else { "pwsh" }
    try { & $psx -NoProfile -ExecutionPolicy Bypass -File $stop | ForEach-Object { Out-Msg "  $_" } } catch { Out-Msg "  could not stop it cleanly: $($_.Exception.Message)" Yellow }
    Start-Sleep -Seconds 2
  }
}

$tmp = Join-Path $Root "downloads\update"
if (Test-Path -LiteralPath $tmp) { Remove-Item -Recurse -Force -LiteralPath $tmp }
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
if ($ZipPath) { $zip = (Resolve-Path -LiteralPath $ZipPath).Path } else {
  $zip = Join-Path $tmp "app.zip"
  Out-Msg "Getting the newest code from GitHub ..."
  Get-AppZip "$Repo/archive/refs/heads/$Branch.zip" $zip
}
Expand-Archive -Path $zip -DestinationPath (Join-Path $tmp "x") -Force
$src = Get-ChildItem -LiteralPath (Join-Path $tmp "x") -Directory | Select-Object -First 1
if (-not $src -or -not (Test-Path -LiteralPath (Join-Path $src.FullName "hub\aio_hub.py"))) { throw "the downloaded zip does not look like AIO Hub" }

$new = Join-Path $Root "app.new"
$old = Join-Path $Root "app.old"
foreach ($d in $new, $old) { if (Test-Path -LiteralPath $d) { Remove-Item -Recurse -Force -LiteralPath $d } }
New-Item -ItemType Directory -Path $new | Out-Null
foreach ($p in "hub", "portable", "scripts", "bin", "LICENSE", "README.md", "api-backend.env.example") {
  $from = Join-Path $src.FullName $p
  if (Test-Path -LiteralPath $from) { Copy-Item -Recurse -Force -LiteralPath $from "$new\" }
}
Out-Msg "Swapping in the new code (your models, chats and settings are not touched) ..."
$swapped = $false
for ($i = 1; $i -le 5 -and -not $swapped; $i++) {
  try {
    Rename-Item -LiteralPath $appDir -NewName "app.old"
    try { Rename-Item -LiteralPath $new -NewName "app"; $swapped = $true } catch { Rename-Item -LiteralPath $old -NewName "app"; throw }
  } catch {
    Out-Msg "  waiting for files to be released ($($_.Exception.Message))" Yellow
    Start-Sleep -Seconds 3
  }
}
if (-not $swapped) { throw "could not replace the app folder; close AIO Hub (AIO-Stop.bat) and run this again. Nothing was changed." }
Remove-Item -Recurse -Force -LiteralPath $old -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force -LiteralPath $tmp -ErrorAction SilentlyContinue

# one-click updater next to AIO-Start.bat for next time
$psx2 = '%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe'
Set-Content -Encoding ASCII (Join-Path $Root "AIO-Update.bat") "@echo off`r`n`"$psx2`" -NoProfile -ExecutionPolicy Bypass -File `"%~dp0app\portable\update.ps1`"`r`npause"

$after = Get-HubVersion (Join-Path $Root "app")
Out-Msg ""
Out-Msg "Updated: v$before -> v$after" Green
if (-not $NoStart) {
  $start = Join-Path $Root "AIO-Start.bat"
  if (Test-Path -LiteralPath $start) { Out-Msg "Starting AIO Hub ..."; Start-Process -FilePath $start -WorkingDirectory $Root } else { Out-Msg "Start it with AIO-Start.bat" }
}
Out-Msg "Done. Refresh the AIO Hub page (Ctrl+F5) once it is up." Green
