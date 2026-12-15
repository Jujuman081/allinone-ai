# PC manager (v2.10): let AIO Hub run your PC from the terminal

Type plain English in the chat. AIO Hub recognises these requests **without asking the model what to do** (the 8B model is bad at tool calling), builds a fixed,
validated terminal command (winget, PowerShell, powercfg, netsh), **shows it to you**, and runs it only after you press **Approve**.
Read-only questions need no approval.

## You can watch it work
* Every command it runs and its live output appear in the **Watch** panel and as "terminal" steps under the answer in the chat.
* Say **"show me the terminal"** and every command that *changes* something opens in a **visible PowerShell window** on your screen (after you approved it),
  so you see it type and run. Say **"hide the terminal"** to turn that off. (Setting: `pcmanage.visible_terminal`.)

## Phrases (typos and capital letters are fine)
| You type | What happens | Approval |
|---|---|---|
| install whatsapp / can you install chrome / download and install vlc / install zoom on my pc | looks the app up with `winget search` (Microsoft Store source included, e.g. WhatsApp = 9NKSQGP7F2NH), shows the exact package + command, then `winget install --id … --exact --silent --accept-package-agreements --accept-source-agreements` | Approve |
| uninstall vlc / remove the zoom app | `winget list` then `winget uninstall --id …` | Approve |
| update chrome / update all my apps | `winget upgrade --id …` / `winget upgrade --all` (shows the list first) | Approve |
| (winget missing, e.g. China ROM) install whatsapp | offers to install **winget**: downloads Microsoft's App Installer from https://aka.ms/getwinget + VCLibs + UI.Xaml 2.8 (resumable), `Add-AppxPackage`, then asks you to approve the exact package | Approve (twice: winget, then the app) |
| (winget cannot be fixed) | falls back to the **official vendor installer** (WhatsApp, Chrome, Firefox, Zoom, Telegram, Spotify, Discord, VS Code, VLC), checks its Authenticode signature is valid, then runs it. Only the vendor's own domain is accepted | Approve |
| install the coding agent / add browser agent / enable the voice add-on | shows the size and starts the resumable add-on download | Approve |
| (any agent hands work to an add-on that isn't installed) | instead of "hand-off limit reached": offers to install it, and the current agent still does what it can | Approve |
| how is my pc / system health / how much ram / disk space / why is my pc slow / check my gpu | RAM, CPU, GPU, disks, battery, uptime, top memory users | none |
| what programs are running / what is using my memory | windows that are open, biggest first | none |
| show startup apps | programs that start with Windows | none |
| is windows up to date / check windows updates | last hotfixes, pending updates, restart needed | none |
| update windows | same, plus opens the Windows Update page (Windows does not allow silent installs from outside) | none |
| check my drivers / update my drivers | display / network / audio / Bluetooth / camera drivers + devices with problems; points to Install-NVIDIA-Driver.bat / optional updates | none |
| what wifi am I connected to / my ip / list wifi networks | `netsh wlan show interfaces`, IP, gateway, DNS (no passwords) | none |
| connect to wifi HomeNet | `netsh wlan connect` (only a network this PC already knows) | Approve |
| turn on dark mode / switch to light mode | theme registry values (current user) | Approve |
| change my windows language to english / my windows is still in chinese, fix it | `Install-Language`, `Set-WinUILanguageOverride`, `Set-WinUserLanguageList`, `Set-Culture`; sign out afterwards | Approve |
| set my region to nigeria | `Set-WinHomeLocation` | Approve |
| set brightness to 40 / increase brightness | WMI brightness (laptops) | Approve |
| mute / unmute / set the volume to 30 / volume up | Windows core-audio API | Approve |
| never sleep when plugged in / set sleep after 30 minutes / turn the screen off after 10 minutes / set power plan to high performance | `powercfg /change …` / `/setactive` | Approve |
| make chrome my default browser | Windows blocks silent changes (anti-hijack); it opens Settings > Default apps for you | none |
| open notepad / open calculator / open chrome / open downloads folder / open display settings | opens it | none |
| close chrome / force close chrome / close the frozen app | lists the matching processes, asks, then `CloseMainWindow` and, for frozen apps, `Stop-Process -Force`. System processes and the hub itself are never offered | Approve |
| find my invoice file / where is my cv pdf / find passport in downloads | searches Desktop, Documents, Downloads, Pictures, Videos, Music | none |
| what are my biggest files | top 15 by size | none |
| organize my downloads | moves files into Images / Videos / Music / Documents / Archives / Installers / Other (never deletes, skips files from the last 15 min and partial downloads) | Approve |
| clean up my downloads | moves installers/archives older than 30 days into `_AIO-old-installers` (never deletes) | Approve |
| undo the last cleanup | puts the moved files back | Approve |
| clean my temp files / free up space | deletes files older than 2 days in your user temp folder only | Approve |
| move invoice march to my desktop | moves one file between your personal folders | Approve |
| turn on the screen helper | enables it and offers the Vision add-on (~6 GB) | Approve |

## What it does NOT do
* It does not click or type in other programs for you. The screen helper can **see and explain** your screen; real mouse/keyboard control is not part of v2.10.
* Default apps cannot be changed silently on Windows 10/11 (by design of Windows).
* It never reads or reveals saved Wi-Fi passwords, credentials, API keys or the hub's own config.
* Phone companion and scheduled jobs cannot use it (they are read-only agents).
* It never installs from unofficial sources, never pipes downloads into a shell, and never runs anything unsigned.

## Security model
* No model-written commands. Each action is a fixed template with validated parts (package id pattern, process names, paths inside your personal folders).
* Everything that changes the PC goes through the **existing approval flow** (`engines.PENDING` / Approve button / `/api/confirm`). It does not need the *Full PC access* switch,
  because it is not free-form shell; Full PC access still guards the model's own commands exactly as before.
* Every command text is also checked against `ALWAYS_REFUSE` and `SECRETS_RE`; every file against `PROTECTED`, `SECRETS_RE` and the system-folder list. `DENY`, `CONFIRM_RE` and the guardrails are untouched.
* Turn the whole thing off with `pcmanage.enabled: false` in the config.

## Updating an existing install
Double-click **Update-AIO-Hub.bat** (from the installer folder). It stops the hub, replaces only the app code in `%LOCALAPPDATA%\AllInOneAI\app` and starts it again. Models, chats, memory and settings are kept.
