#!/usr/bin/env bash
# Windows hardening checks that run on Linux/macOS: PSScriptAnalyzer over every .ps1 and -DryRun of the installer and launchers.
# Needs PowerShell 7 (pwsh) and PSScriptAnalyzer; set AIO_PWSH and AIO_PSA (path to PSScriptAnalyzer.psd1) if they are not on the default path.
set -euo pipefail
cd "$(dirname "$0")/.."
PWSH="${AIO_PWSH:-$(command -v pwsh || echo /home/box/tools/pwsh/pwsh)}"
PSA="${AIO_PSA:-/home/box/tools/psmods/PSScriptAnalyzer/PSScriptAnalyzer.psd1}"
export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1
echo "== PSScriptAnalyzer"
"$PWSH" -NoProfile -Command "Import-Module '$PSA'; \$r = Get-ChildItem -Recurse -Filter *.ps1 | Where-Object { \$_.FullName -notmatch '[\\\\/]\.git[\\\\/]' } | ForEach-Object { Invoke-ScriptAnalyzer -Path \$_.FullName -Severity Error,Warning,Information }; if (\$r) { \$r | Format-Table ScriptName,Line,Severity,RuleName,Message -AutoSize | Out-String -Width 200; exit 1 } else { 'clean' }"
echo "== install.ps1 -DryRun"
"$PWSH" -NoProfile -File install.ps1 -DryRun -Portable "$(mktemp -u -d)" | tail -4
