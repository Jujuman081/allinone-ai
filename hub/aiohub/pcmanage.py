"""PC manager (v2.10): "manage my Windows PC like a human" with deterministic handlers.

What it does (see docs/PC-MANAGEMENT.md for the exact phrases):
  read-only (no approval): system health / disk / RAM / CPU / GPU / battery, running programs, startup apps, Windows Update status, drivers,
                           Wi-Fi + network info, find files, biggest files, open an app / folder / Settings page
  changes (ALWAYS need the user's click on Approve, through engines.PENDING): install / uninstall / update apps (winget, with a winget bootstrap and
                           official-vendor fallback), dark mode, display language, region, brightness, volume, sleep / screen timeout / power plan,
                           Wi-Fi connect (known networks only), close a frozen program, organize / clean Downloads (moves, reversible), clean temp files,
                           move a file, install a missing add-on, switch on the screen helper.

Security model: these actions are NOT free-form shell. Each one is built from validated parts (fixed templates, id/name regexes, fixed official URLs), shown to the
user in the approval box, and executed only after Approve. They therefore do not need the Full PC access switch (that switch is for the model's own free-form
commands, which still go through DENY / CONFIRM_RE / ALWAYS_REFUSE / PROTECTED / SECRETS_RE unchanged). Every command text is additionally checked against
ALWAYS_REFUSE and SECRETS_RE, and every file path against PROTECTED / SECRETS_RE. Nothing here touches other people's devices."""
import json, os, re, shutil, sys, tempfile, time
from . import config, guard, pcapps
from .pcapps import ps, run_cmd, _ok, _bad, _tail

KF = {}          # cached known folders


# ------------------------------------------------------------------ helpers
def pend(name, args, reason, summary):
    """Register an approval request in the EXISTING engines.PENDING table and return the confirm dict the UI renders (Approve / Deny)."""
    from . import engines
    pid = os.urandom(6).hex()
    engines.PENDING[pid] = {"name": name, "args": args, "exp": time.time() + 900}
    return {"id": pid, "tool": name, "summary": summary[:900], "reason": reason}


def _r(text, route, confirm=None, steps=None, via="built-in"):
    r = {"text": text, "via": via, "model": "-", "engine": "pc", "route": "pc manager: " + route, "steps": steps or []}
    if confirm:
        r["confirm"] = confirm
    return r


def known_folders():
    if KF:
        return KF
    home = os.path.expanduser("~")
    d = {"desktop": os.path.join(home, "Desktop"), "documents": os.path.join(home, "Documents"), "downloads": os.path.join(home, "Downloads"),
         "pictures": os.path.join(home, "Pictures"), "videos": os.path.join(home, "Videos"), "music": os.path.join(home, "Music")}
    if pcapps.IS_WIN:
        rc, out = ps("$s=New-Object -ComObject Shell.Application;'desktop='+[Environment]::GetFolderPath('Desktop');'documents='+[Environment]::GetFolderPath('MyDocuments');"
                     "'pictures='+[Environment]::GetFolderPath('MyPictures');'videos='+[Environment]::GetFolderPath('MyVideos');'music='+[Environment]::GetFolderPath('MyMusic');"
                     "'downloads='+$s.NameSpace('shell:Downloads').Self.Path", timeout=30)
        for line in out.splitlines():
            k, _, v = line.strip().partition("=")
            if k in d and v and os.path.isdir(v):
                d[k] = v
    KF.update(d)
    return KF


def _path_ok(p):
    """A file path this module may touch: never credentials / hub config / system folders."""
    from . import engines
    rp = os.path.realpath(p)
    return not (engines.PROTECTED.search(rp) or engines.SECRETS_RE.search(rp) or engines.SYSTEM_PATH.match(rp))


def _log(tool, args, decision):
    try:
        from . import engines
        engines.cmd_log(tool, args, decision, False)
    except Exception:
        pass


def _human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


# ------------------------------------------------------------------ read-only info
HEALTH_PS = (r"$os=Get-CimInstance Win32_OperatingSystem;$t=[math]::Round($os.TotalVisibleMemorySize/1MB,1);$f=[math]::Round($os.FreePhysicalMemory/1MB,1);"
             r"'RAM: '+[math]::Round($t-$f,1)+' GB used of '+$t+' GB ('+$f+' GB free)';"
             r"$c=Get-CimInstance Win32_Processor|Select-Object -First 1;'CPU: '+$c.Name.Trim()+' - load '+$c.LoadPercentage+'% - '+$c.NumberOfLogicalProcessors+' threads';"
             r"Get-CimInstance Win32_VideoController|ForEach-Object{'GPU: '+$_.Name+' (driver '+$_.DriverVersion+')'};"
             r"Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3'|ForEach-Object{'Disk '+$_.DeviceID+' '+[math]::Round($_.FreeSpace/1GB,1)+' GB free of '+[math]::Round($_.Size/1GB,1)+' GB'};"
             r"$u=(Get-Date)-$os.LastBootUpTime;'Uptime: '+[int]$u.TotalHours+' hours (a restart helps if this is high)';"
             r"$b=Get-CimInstance Win32_Battery;if($b){'Battery: '+$b.EstimatedChargeRemaining+'%'};"
             r"'Top memory users:';Get-Process|Sort-Object WorkingSet64 -Descending|Select-Object -First 6|ForEach-Object{'  '+$_.ProcessName+' '+[int]($_.WorkingSet64/1MB)+' MB'}")
PROCS_PS = (r"Get-Process|Where-Object{$_.MainWindowTitle}|Sort-Object WorkingSet64 -Descending|ForEach-Object{'{0}|{1}|{2} MB|{3}' -f $_.Id,$_.ProcessName,[int]($_.WorkingSet64/1MB),$_.MainWindowTitle}")
STARTUP_PS = r"Get-CimInstance Win32_StartupCommand|ForEach-Object{$_.Name+' | '+$_.Command+' | '+$_.Location}"
WINUPDATE_PS = (r"'Last installed updates:';Get-HotFix|Sort-Object InstalledOn -Descending|Select-Object -First 5|ForEach-Object{'  '+$_.HotFixID+' '+$_.InstalledOn.ToString('yyyy-MM-dd')};"
                r"$rb=(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')-or(Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending');"
                r"'Restart needed: '+$rb;'Windows Update service: '+(Get-Service wuauserv).Status;"
                r"try{$s=New-Object -ComObject Microsoft.Update.Session;$q=$s.CreateUpdateSearcher().Search('IsInstalled=0 and IsHidden=0');'Pending updates: '+$q.Updates.Count;"
                r"$q.Updates|Select-Object -First 12|ForEach-Object{'  - '+$_.Title}}catch{'Could not reach Windows Update: '+$_.Exception.Message}")
DRIVERS_PS = (r"Get-CimInstance Win32_PnPSignedDriver|Where-Object{$_.DeviceName -and ($_.DeviceClass -in 'DISPLAY','NET','MEDIA','BLUETOOTH','AUDIOENDPOINT','CAMERA','BIOMETRIC')}|"
              r"Sort-Object DeviceClass|ForEach-Object{$_.DeviceClass+': '+$_.DeviceName+' v'+$_.DriverVersion+' ('+$(if($_.DriverDate){$_.DriverDate.ToString('yyyy-MM-dd')})+')'};"
              r"'Devices with problems:';$p=Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue|Where-Object{$_.Status -in 'Error','Degraded','Unknown'};"
              r"if($p){$p|ForEach-Object{'  '+$_.FriendlyName+' ['+$_.Status+']'}}else{'  none'}")
WIFI_PS = (r"netsh wlan show interfaces;'--- addresses ---';Get-NetIPConfiguration|ForEach-Object{$_.InterfaceAlias+': IPv4 '+($_.IPv4Address.IPAddress -join ',')+' gateway '+($_.IPv4DefaultGateway.NextHop -join ',')+' DNS '+($_.DNSServer.ServerAddresses -join ',')}")
WIFILIST_PS = r"netsh wlan show networks mode=bssid"


def _linux_health(parts):
    out = []
    if "ram" in parts:
        try:
            mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo") if ":" in l}
            tot, av = mi["MemTotal"] / 1048576, mi.get("MemAvailable", 0) / 1048576
            out.append(f"RAM: {tot - av:.1f} GB used of {tot:.1f} GB ({av:.1f} GB free)")
        except Exception:
            pass
    if "cpu" in parts:
        try:
            out.append(f"CPU: {os.cpu_count()} threads, load average {', '.join('%.2f' % x for x in os.getloadavg())}")
        except Exception:
            pass
    if "gpu" in parts and shutil.which("nvidia-smi"):
        rc, o = run_cmd(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,temperature.gpu,driver_version", "--format=csv,noheader"], timeout=20)
        if rc == 0:
            out.append("GPU: " + o.strip())
    if "disk" in parts:
        for p in dict.fromkeys(["/", os.path.expanduser("~")]):
            u = shutil.disk_usage(p)
            out.append(f"Disk {p}: {_human(u.free)} free of {_human(u.total)}")
    return out


def health_text(parts=("ram", "cpu", "gpu", "disk", "extra")):
    if pcapps.IS_WIN:
        rc, out = ps(HEALTH_PS, timeout=60)
        lines = [l.rstrip() for l in out.splitlines() if l.strip()]
        if "extra" in parts and shutil.which("nvidia-smi"):
            rc2, o2 = run_cmd(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader"], timeout=20)
            if rc2 == 0 and o2.strip():
                lines.insert(3, "GPU now (util, VRAM used/total, temp): " + o2.strip())
        if parts != ("ram", "cpu", "gpu", "disk", "extra"):
            keep = {"ram": "RAM:", "cpu": "CPU:", "gpu": "GPU", "disk": "Disk "}
            lines = [l for l in lines if any(l.startswith(keep[p]) for p in parts if p in keep)]
        return "\n".join(lines) or "I couldn't read the system status: " + out[:200]
    return "\n".join(_linux_health(parts)) or "I couldn't read the system status here."


def list_programs():
    if pcapps.IS_WIN:
        rc, out = ps(PROCS_PS, timeout=40)
        rows = [l.split("|", 3) for l in out.splitlines() if l.count("|") >= 3]
        return "\n".join(f"- {r[3].strip()[:60]} ({r[1]}, pid {r[0]}, {r[2]})" for r in rows[:25]) or "No windowed programs found."
    rc, out = run_cmd(["ps", "-eo", "pid,comm,%mem", "--sort=-%mem"], timeout=20)
    return "\n".join(out.splitlines()[:15])


def startup_apps():
    if not pcapps.IS_WIN:
        return None
    rc, out = ps(STARTUP_PS, timeout=40)
    rows = [l.strip() for l in out.splitlines() if l.strip()]
    return rows


# ------------------------------------------------------------------ files
SKIP_DIRS = {"appdata", "node_modules", ".git", "$recycle.bin", "windows", "program files", "program files (x86)", "programdata", "__pycache__"}


def find_files(query, roots=None, limit=25, seconds=20, depth=6):
    toks = [t for t in re.split(r"[\s_\-.]+", query.lower()) if t]
    if not toks:
        return []
    roots = roots or [v for v in known_folders().values()]
    seen, out, t0 = set(), [], time.time()
    for root in roots:
        if not os.path.isdir(root):
            continue
        base = root.rstrip(os.sep).count(os.sep)
        for dp, dns, fns in os.walk(root):
            if time.time() - t0 > seconds or len(out) >= 400:
                break
            dns[:] = [d for d in dns if not d.startswith(".") and d.lower() not in SKIP_DIRS and dp.count(os.sep) - base < depth]
            for fn in fns + dns:
                low = fn.lower()
                if all(t in low for t in toks):
                    p = os.path.join(dp, fn)
                    if p in seen or not _path_ok(p):
                        continue
                    seen.add(p)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    out.append((st.st_mtime, st.st_size, p, os.path.isdir(p)))
    out.sort(reverse=True)
    return out[:limit]


def biggest_files(n=15, seconds=25):
    t0, files = time.time(), []
    for root in known_folders().values():
        for dp, dns, fns in os.walk(root):
            if time.time() - t0 > seconds:
                break
            dns[:] = [d for d in dns if not d.startswith(".") and d.lower() not in SKIP_DIRS]
            for fn in fns:
                p = os.path.join(dp, fn)
                try:
                    files.append((os.path.getsize(p), p))
                except OSError:
                    pass
    files.sort(reverse=True)
    return files[:n]


CATS = {"Images": "jpg jpeg png gif bmp webp heic svg tif tiff ico raw", "Videos": "mp4 mkv avi mov wmv flv webm m4v 3gp", "Music": "mp3 wav flac aac m4a ogg wma opus",
        "Documents": "pdf doc docx xls xlsx ppt pptx txt rtf odt ods csv epub md", "Archives": "zip rar 7z tar gz bz2 xz iso", "Installers": "exe msi msix msixbundle appx apk dmg deb"}
EXT_CAT = {e: c for c, es in CATS.items() for e in es.split()}
PARTIAL = {"crdownload", "part", "tmp", "download", "partial", "opdownload", "aria2"}
OLD_EXT = set(CATS["Installers"].split()) | set(CATS["Archives"].split())


def _top_files(root):
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out = []
    for fn in names:
        p = os.path.join(root, fn)
        if fn.startswith(".") or fn.lower() in ("desktop.ini", "thumbs.db") or not os.path.isfile(p) or os.path.islink(p):
            continue
        ext = fn.rsplit(".", 1)[-1].lower() if "." in fn else ""
        if ext in PARTIAL:
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        if time.time() - st.st_mtime < 900:                  # still being downloaded or just used
            continue
        out.append((fn, ext, st))
    return out


def _dedupe(dst):
    if not os.path.exists(dst):
        return dst
    b, e = os.path.splitext(dst)
    i = 1
    while os.path.exists(f"{b} ({i}){e}"):
        i += 1
    return f"{b} ({i}){e}"


def plan_organize(root):
    moves, counts = [], {}
    for fn, ext, st in _top_files(root):
        cat = EXT_CAT.get(ext, "Other")
        counts[cat] = counts.get(cat, 0) + 1
        moves.append([os.path.join(root, fn), os.path.join(root, cat, fn)])
    return moves[:3000], counts


def plan_old_installers(root, days=30):
    moves, size = [], 0
    dstdir = os.path.join(root, "_AIO-old-installers")
    for fn, ext, st in _top_files(root):
        if ext in OLD_EXT and time.time() - st.st_mtime > days * 86400:
            moves.append([os.path.join(root, fn), os.path.join(dstdir, fn)])
            size += st.st_size
    return moves[:3000], size


def exec_moves(a):
    root = os.path.realpath(a["root"])
    if root not in [os.path.realpath(v) for v in known_folders().values()]:
        return _bad("That folder isn't one of your personal folders, so I won't touch it.")
    done, skipped = [], 0
    for src, dst in a["moves"][:3000]:
        try:
            rs, rd = os.path.realpath(src), os.path.realpath(os.path.dirname(dst))
            if os.path.dirname(rs) != root or not (rd == root or os.path.dirname(rd) == root) or not os.path.isfile(src) or not _path_ok(src):
                skipped += 1
                continue
            os.makedirs(rd, exist_ok=True)
            final = _dedupe(os.path.join(rd, os.path.basename(dst)))
            shutil.move(src, final)
            done.append({"from": src, "to": final})
        except OSError:
            skipped += 1
    logdir = os.path.join(config.root(), "data", "logs")
    os.makedirs(logdir, exist_ok=True)
    lp = os.path.join(logdir, time.strftime("pc-moves-%Y%m%d-%H%M%S.json"))
    with open(lp, "w", encoding="utf-8") as f:
        json.dump({"root": root, "moves": done}, f)
    return _ok(f"Moved {len(done)} file(s)" + (f", skipped {skipped}" if skipped else "") + ". Nothing was deleted. To undo, say \"undo the last cleanup\".")


def last_move_log():
    d = os.path.join(config.root(), "data", "logs")
    if not os.path.isdir(d):
        return None
    logs = sorted(f for f in os.listdir(d) if f.startswith("pc-moves-") and f.endswith(".json"))
    for f in reversed(logs):
        try:
            data = json.load(open(os.path.join(d, f), encoding="utf-8"))
        except Exception:
            continue
        if data.get("moves") and not data.get("undone"):
            return os.path.join(d, f), data
    return None


def exec_undo(a):
    lp = a["log"]
    if os.path.dirname(os.path.realpath(lp)) != os.path.realpath(os.path.join(config.root(), "data", "logs")):
        return _bad("Unexpected log location.")
    data = json.load(open(lp, encoding="utf-8"))
    root, n = os.path.realpath(data["root"]), 0
    for m in data["moves"]:
        try:
            if os.path.dirname(os.path.realpath(m["from"])) == root and os.path.isfile(m["to"]) and not os.path.exists(m["from"]) and _path_ok(m["to"]):
                shutil.move(m["to"], m["from"])
                n += 1
        except OSError:
            pass
    data["undone"] = True
    json.dump(data, open(lp, "w", encoding="utf-8"))
    for d in {os.path.dirname(m["to"]) for m in data["moves"]}:
        try:
            os.rmdir(d)                                   # only removes the now-empty category folders
        except OSError:
            pass
    return _ok(f"Put {n} file(s) back where they were.")


def temp_dir():
    t = os.path.realpath(tempfile.gettempdir())
    return t if os.path.basename(t).lower() in ("temp", "tmp", "t") and t.count(os.sep) >= 2 else None


def temp_candidates(days=2, seconds=20):
    t = temp_dir()
    if not t:
        return t, [], 0
    cut, t0, files, size = time.time() - days * 86400, time.time(), [], 0
    for dp, dns, fns in os.walk(t):
        if time.time() - t0 > seconds or len(files) > 20000:
            break
        for fn in fns:
            p = os.path.join(dp, fn)
            try:
                st = os.lstat(p)
                if st.st_mtime < cut and not os.path.islink(p) and (os.name == "nt" or st.st_uid == os.getuid()):
                    files.append(p)
                    size += st.st_size
            except OSError:
                pass
    return t, files, size


def exec_clean_temp(a):
    t, files, size = temp_candidates()
    if not t or os.path.realpath(t) != os.path.realpath(a["dir"]):
        return _bad("The temp folder changed; nothing was deleted.")
    freed = n = 0
    for p in files:
        try:
            sz = os.path.getsize(p)
            os.remove(p)
            freed += sz
            n += 1
        except OSError:
            pass                                          # in use by a running program: leave it
    for dp, dns, fns in os.walk(t, topdown=False):
        if dp != t:
            try:
                os.rmdir(dp)
            except OSError:
                pass
    return _ok(f"Deleted {n} old temp file(s), freed {_human(freed)}. Files in use were left alone.")


def exec_move_file(a):
    src, dst = a["src"], a["dst_dir"]
    fk = [os.path.realpath(v) for v in known_folders().values()]
    if os.path.realpath(dst) not in fk or not os.path.isfile(src) or not _path_ok(src):
        return _bad("I can only move files into your personal folders, and that file isn't allowed or is gone.")
    os.makedirs(dst, exist_ok=True)
    final = _dedupe(os.path.join(dst, os.path.basename(src)))
    shutil.move(src, final)
    return _ok(f"Moved to {final}")


# ------------------------------------------------------------------ settings (changes)
LANGS = {"english": "en-US", "us english": "en-US", "english us": "en-US", "american english": "en-US", "uk english": "en-GB", "british english": "en-GB", "english uk": "en-GB",
         "french": "fr-FR", "spanish": "es-ES", "german": "de-DE", "portuguese": "pt-BR", "arabic": "ar-SA", "chinese": "zh-CN", "hindi": "hi-IN", "russian": "ru-RU",
         "italian": "it-IT", "turkish": "tr-TR", "swahili": "sw-KE", "hausa": "ha-Latn-NG", "yoruba": "yo-NG", "igbo": "ig-NG", "japanese": "ja-JP", "korean": "ko-KR"}
COUNTRIES = {"nigeria": "NG", "ghana": "GH", "kenya": "KE", "south africa": "ZA", "united states": "US", "usa": "US", "us": "US", "america": "US", "united kingdom": "GB", "uk": "GB",
             "britain": "GB", "canada": "CA", "india": "IN", "china": "CN", "france": "FR", "germany": "DE", "egypt": "EG", "ethiopia": "ET", "uganda": "UG", "tanzania": "TZ",
             "cameroon": "CM", "senegal": "SN", "ireland": "IE", "australia": "AU", "uae": "AE", "dubai": "AE", "saudi arabia": "SA", "brazil": "BR"}
PAGES = {"display": "display", "screen": "display", "sound": "sound", "audio": "sound", "volume": "sound", "wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network",
         "internet": "network", "bluetooth": "bluetooth", "default apps": "defaultapps", "default app": "defaultapps", "apps": "appsfeatures", "installed apps": "appsfeatures",
         "startup apps": "startupapps", "startup": "startupapps", "windows update": "windowsupdate", "updates": "windowsupdate", "update": "windowsupdate",
         "language": "regionlanguage", "region": "regionformatting", "date and time": "dateandtime", "time": "dateandtime", "power": "powersleep", "battery": "batterysaver",
         "sleep": "powersleep", "storage": "storagesense", "privacy": "privacy", "personalization": "personalization", "background": "personalization-background",
         "notifications": "notifications", "accounts": "yourinfo", "about": "about", "printers": "printers", "mouse": "mousetouchpad", "keyboard": "typing", "night light": "nightlight"}

AUDIO_CS = r"""using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume { int f(); int g(); int h(); int i(); int SetMasterVolumeLevelScalar(float fLevel, System.Guid pguidEventContext); int j(); int GetMasterVolumeLevelScalar(out float pfLevel); int k(); int l(); int m(); int n(); int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, System.Guid pguidEventContext); int GetMute(out bool pbMute); }
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref System.Guid id, int clsCtx, int activationParams, out IAudioEndpointVolume aev); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int f(); int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice endpoint); }
[ComImport, Guid("BCDE0395-E52F-49B1-8E9F-E8FFC4A5C0C5")] class MMDeviceEnumeratorComObject { }
public class AioAudio {
  static IAudioEndpointVolume Vol() {
    var en = new MMDeviceEnumeratorComObject() as IMMDeviceEnumerator; IMMDevice dev = null;
    Marshal.ThrowExceptionForHR(en.GetDefaultAudioEndpoint(0, 1, out dev));
    IAudioEndpointVolume epv = null; var g = typeof(IAudioEndpointVolume).GUID;
    Marshal.ThrowExceptionForHR(dev.Activate(ref g, 23, 0, out epv)); return epv; }
  public static float Volume { get { float v = -1; Marshal.ThrowExceptionForHR(Vol().GetMasterVolumeLevelScalar(out v)); return v; } set { Marshal.ThrowExceptionForHR(Vol().SetMasterVolumeLevelScalar(value, System.Guid.Empty)); } }
  public static bool Mute { get { bool m; Marshal.ThrowExceptionForHR(Vol().GetMute(out m)); return m; } set { Marshal.ThrowExceptionForHR(Vol().SetMute(value, System.Guid.Empty)); } }
}"""
VOLUME_PS = ("Add-Type -TypeDefinition @'\n" + AUDIO_CS + "\n'@;\n"
             "$a=$env:AIO_ARG_ACT;switch($a){'mute'{[AioAudio]::Mute=$true;'Muted'}'unmute'{[AioAudio]::Mute=$false;'Unmuted'}"
             "'set'{[AioAudio]::Mute=$false;[AioAudio]::Volume=[math]::Max(0,[math]::Min(1,[int]$env:AIO_ARG_V/100));'Volume set to '+$env:AIO_ARG_V+'%'}"
             "'delta'{$n=[math]::Max(0,[math]::Min(1,[AioAudio]::Volume+[int]$env:AIO_ARG_V/100));[AioAudio]::Volume=$n;'Volume now '+[int]($n*100)+'%'}}")
DARK_PS = ("$v=[int]($env:AIO_ARG_V -eq 'light');$k='HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize';"
           "Set-ItemProperty -Path $k -Name AppsUseLightTheme -Value $v -Type DWord;Set-ItemProperty -Path $k -Name SystemUsesLightTheme -Value $v -Type DWord;'Theme set to '+$env:AIO_ARG_V+' mode'")
LANG_PS = ("$l=$env:AIO_ARG_L;$o=@();if(Get-Command Install-Language -ErrorAction SilentlyContinue){try{Install-Language -Language $l -ErrorAction Stop|Out-Null;$o+='language pack ready'}catch{$o+='language pack: '+$_.Exception.Message}};"
           "try{Set-WinUILanguageOverride -Language $l -ErrorAction Stop;$o+='display language set'}catch{$o+='display language: '+$_.Exception.Message};"
           "try{Set-WinUserLanguageList (New-WinUserLanguageList $l) -Force -ErrorAction Stop;$o+='language list set'}catch{$o+='language list: '+$_.Exception.Message};"
           "try{Set-Culture $l -ErrorAction Stop;$o+='date/number format set'}catch{$o+='format: '+$_.Exception.Message};[string]::Join('; ',$o)")
REGION_PS = "$g=[System.Globalization.RegionInfo]::new($env:AIO_ARG_C);Set-WinHomeLocation -GeoId $g.GeoId;'Region set to '+$g.EnglishName"
BRIGHT_PS = ("$m=Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue|Select-Object -First 1;"
             "if(-not $m){'This display has no software brightness control (desktop monitor?). Use the buttons on the monitor.'}else{"
             "$t=if($env:AIO_ARG_V){[int]$env:AIO_ARG_V}else{[int]$m.CurrentBrightness+[int]$env:AIO_ARG_D};$t=[math]::Max(0,[math]::Min(100,$t));"
             "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods|Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{Timeout=1;Brightness=$t}|Out-Null;'Brightness set to '+$t+'%'}")


def setting_plan(key, val):
    """-> (summary, args) for a validated setting change, or (None, error text)."""
    if key == "dark_mode" and val in ("dark", "light"):
        return f"Switch Windows apps and system to {val} mode (writes AppsUseLightTheme / SystemUsesLightTheme under HKCU\\...\\Themes\\Personalize, current user only).", {"key": key, "val": val}
    if key == "language" and re.fullmatch(r"[a-z]{2,3}(-[A-Za-z]{2,4}){1,2}", val or ""):
        return (f"Set the Windows display language, input language list and date/number format to {val} for your user (Install-Language if available, Set-WinUILanguageOverride, "
                "Set-WinUserLanguageList, Set-Culture). You must sign out and back in afterwards."), {"key": key, "val": val}
    if key == "region" and re.fullmatch(r"[A-Z]{2}", val or ""):
        return f"Set your Windows region (home location) to {val} (Set-WinHomeLocation).", {"key": key, "val": val}
    if key == "brightness" and re.fullmatch(r"-?\d{1,3}", str(val)):
        return (f"Set screen brightness to {val}%." if not str(val).startswith(("-", "+")) else f"Change screen brightness by {val} points."), {"key": key, "val": str(val)}
    if key == "volume" and re.fullmatch(r"(mute|unmute|set:\d{1,3}|delta:-?\d{1,3})", str(val)):
        return f"Sound: {val.replace(':', ' ')} (default speakers).", {"key": key, "val": val}
    if key == "sleep" and re.fullmatch(r"(ac|dc|both):\d{1,4}", str(val)):
        scope, m = val.split(":")
        return f"Make the PC sleep after {'never' if m == '0' else m + ' minutes'} ({'plugged in' if scope == 'ac' else 'on battery' if scope == 'dc' else 'plugged in and on battery'}) with powercfg /change standby-timeout.", {"key": key, "val": val}
    if key == "screen_off" and re.fullmatch(r"(ac|dc|both):\d{1,4}", str(val)):
        scope, m = val.split(":")
        return f"Turn the screen off after {'never' if m == '0' else m + ' minutes'} ({'plugged in' if scope == 'ac' else 'on battery' if scope == 'dc' else 'plugged in and on battery'}) with powercfg /change monitor-timeout.", {"key": key, "val": val}
    if key == "power_plan" and val in ("balanced", "performance", "saver"):
        return f"Switch the power plan to {val} (powercfg /setactive).", {"key": key, "val": val}
    if key == "wifi_connect" and re.fullmatch(r"[\w .\-']{1,32}", val or ""):
        return f"Connect to the saved Wi-Fi network \"{val}\" (netsh wlan connect). Only networks this PC already knows.", {"key": key, "val": val}
    return None, "unsupported setting"


def exec_setting(a):
    key, val = a["key"], a["val"]
    if not pcapps.IS_WIN:
        return _bad("These settings changes are for Windows. On this system open the system settings app.")
    if key == "dark_mode":
        rc, out = ps(DARK_PS, change=True, v=val)
    elif key == "language":
        rc, out = ps(LANG_PS, timeout=900, change=True, l=val)
        out = out.strip() + "\nSign out and back in (or restart) to see the new display language. For the Windows sign-in screen and old programs, also open Region > Administrative > Change system locale."
    elif key == "region":
        rc, out = ps(REGION_PS, change=True, c=val)
    elif key == "brightness":
        rc, out = ps(BRIGHT_PS, change=True, **({"d": val} if val.startswith(("-", "+")) else {"v": val}))
    elif key == "volume":
        act, _, v = val.partition(":")
        rc, out = ps(VOLUME_PS, change=True, act=act, v=v or "0")
    elif key in ("sleep", "screen_off"):
        scope, m = val.split(":")
        item = "standby-timeout" if key == "sleep" else "monitor-timeout"
        outs = []
        for s in (("ac", "dc") if scope == "both" else (scope,)):
            rc, o = run_cmd(["powercfg", "/change", f"{item}-{s}", m], timeout=20, change=True)
            outs.append(o.strip() if rc != 0 else "ok")
        out = f"{'Sleep' if key == 'sleep' else 'Screen-off'} timeout set to {'never' if m == '0' else m + ' min'}." if all(o == "ok" for o in outs) else "; ".join(outs)
        rc = 0 if all(o == "ok" for o in outs) else 1
    elif key == "power_plan":
        rc, out = run_cmd(["powercfg", "/setactive", {"balanced": "SCHEME_BALANCED", "performance": "SCHEME_MIN", "saver": "SCHEME_MAX"}[val]], timeout=20, change=True)
        out = out.strip() or f"Power plan is now {val}."
    elif key == "wifi_connect":
        rc, out = run_cmd(["netsh", "wlan", "connect", "name=" + val], timeout=40, change=True)
    else:
        return _bad("Unknown setting.")
    _log("pc_" + key, {"value": val}, "approved")
    return (_ok if rc == 0 else _bad)(_tail(out, 700) or "Done.")


# ------------------------------------------------------------------ open things (no approval: only opens a window)
PROGRAMS = {"notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe", "task manager": "taskmgr.exe", "file explorer": "explorer.exe",
            "explorer": "explorer.exe", "control panel": "control.exe", "settings": "ms-settings:", "snipping tool": "snippingtool.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe",
            "powershell": "powershell.exe", "terminal": "wt.exe", "device manager": "devmgmt.msc", "disk management": "diskmgmt.msc", "chrome": "chrome", "google chrome": "chrome",
            "edge": "msedge", "firefox": "firefox", "word": "winword", "excel": "excel", "powerpoint": "powerpnt", "whatsapp": "whatsapp:", "spotify": "spotify:", "vlc": "vlc",
            "zoom": "zoom", "telegram": "telegram", "discord": "discord", "vscode": "code", "vs code": "code", "steam": "steam:", "camera": "microsoft.windows.camera:",
            "microsoft store": "ms-windows-store:", "store": "ms-windows-store:", "clock": "ms-clock:", "maps": "bingmaps:", "mail": "outlookmail:"}


def open_target(target):
    if pcapps.IS_WIN:
        return run_cmd(["cmd", "/c", "start", "", target], timeout=20)
    if sys.platform == "darwin":
        return run_cmd(["open", target], timeout=20)
    return run_cmd(["xdg-open", target], timeout=20)


# ------------------------------------------------------------------ processes (close)
PROC_ALIASES = {"chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "firefox": "firefox", "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
                "whatsapp": "whatsapp", "vlc": "vlc", "spotify": "spotify", "zoom": "zoom", "telegram": "telegram", "discord": "discord", "notepad": "notepad",
                "calculator": "calculatorapp", "paint": "mspaint", "teams": "ms-teams", "steam": "steam", "obs": "obs64", "vscode": "code", "vs code": "code", "brave": "brave"}
PROTECTED_PROCS = {"system", "idle", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "svchost", "dwm", "explorer", "fontdrvhost", "audiodg", "spoolsv",
                   "msmpeng", "securityhealthservice", "sihost", "ctfmon", "taskhostw", "runtimebroker", "searchhost", "startmenuexperiencehost", "shellexperiencehost", "lsm",
                   "python", "pythonw", "python3", "ollama", "ollama app", "node", "openclaw", "powershell", "pwsh", "conhost", "wmiprvse", "memory compression", "systemsettings"}


def find_procs(name=None, frozen=False):
    """-> list of {"pid","name","mb","title"} (Windows: Get-Process; elsewhere: ps)."""
    out = []
    if pcapps.IS_WIN:
        if frozen:
            script = "Get-Process|Where-Object{-not $_.Responding}|ForEach-Object{'{0}|{1}|{2}|{3}' -f $_.Id,$_.ProcessName,[int]($_.WorkingSet64/1MB),$_.MainWindowTitle}"
            rc, text = ps(script, timeout=40)
        else:
            script = "Get-Process|Where-Object{$_.ProcessName -like ($env:AIO_ARG_NAME+'*')}|ForEach-Object{'{0}|{1}|{2}|{3}' -f $_.Id,$_.ProcessName,[int]($_.WorkingSet64/1MB),$_.MainWindowTitle}"
            rc, text = ps(script, timeout=40, name=name)
        for l in text.splitlines():
            p = l.split("|", 3)
            if len(p) == 4 and p[0].strip().isdigit():
                out.append({"pid": int(p[0]), "name": p[1], "mb": p[2], "title": p[3].strip()})
    else:
        rc, text = run_cmd(["ps", "-eo", "pid,comm,rss"], timeout=20)
        for l in text.splitlines()[1:]:
            p = l.split(None, 2)
            if len(p) == 3 and p[0].isdigit() and name and p[1].lower().startswith(name.lower()):
                out.append({"pid": int(p[0]), "name": p[1], "mb": str(int(p[2]) // 1024), "title": ""})
    return [p for p in out if p["name"].lower() not in PROTECTED_PROCS and p["pid"] != os.getpid() and p["pid"] > 4]


def exec_close(a):
    targets = [(int(p), str(n)) for p, n in a["procs"] if re.fullmatch(r"[A-Za-z0-9 ._\-]{1,60}", str(n)) and n.lower() not in PROTECTED_PROCS]
    if not targets:
        return _bad("Nothing to close.")
    if pcapps.IS_WIN:
        spec = ",".join(f"{p}:{n.replace(' ', '_')}" for p, n in targets)
        script = ("$t=$env:AIO_ARG_T.Split(',');$f=$env:AIO_ARG_F -eq '1';$r=@();foreach($e in $t){$p,$n=$e.Split(':');$x=Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue;"
                  "if($x -and $x.ProcessName.Replace(' ','_') -eq $n){[void]$x.CloseMainWindow()}};Start-Sleep 5;"
                  "foreach($e in $t){$p,$n=$e.Split(':');$x=Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue;if(-not $x){$r+=$n+': closed'}elseif($f -and $x.ProcessName.Replace(' ','_') -eq $n){Stop-Process -Id ([int]$p) -Force;$r+=$n+': force-closed (unsaved work in it is lost)'}else{$r+=$n+': still running'}};"
                  "$r -join [Environment]::NewLine")
        rc, out = ps(script, timeout=60, change=True, t=spec, f="1" if a.get("force") else "0")
    else:
        import signal
        res = []
        for p, n in targets:
            rc, o = run_cmd(["ps", "-p", str(p), "-o", "comm="], timeout=10)
            if rc == 0 and o.strip() == n:
                try:
                    os.kill(p, signal.SIGKILL if a.get("force") else signal.SIGTERM)
                    res.append(f"{n}: asked to close")
                except OSError as e:
                    res.append(f"{n}: {e}")
        out, rc = "\n".join(res), 0
    _log("pc_close", {"procs": [n for _, n in targets]}, "approved")
    return (_ok if rc == 0 else _bad)(out.strip() or "Done.")


# ------------------------------------------------------------------ execution entry (engines.execute_pending calls this for every name starting with "pc_")
def execute(name, args):
    pcapps.tx_begin()
    res = _execute(name, args)
    rows = pcapps.tx_rows()
    if rows and isinstance(res, dict):
        res["text"] = (res.get("text") or "") + "\n\nTerminal (what I ran):\n" + "\n".join(f"PS> {r['cmd'][:260]}\n{r['out'][-260:]}" for r in rows[:8])
    return res


def _execute(name, args):
    _log(name, {k: v for k, v in args.items() if k not in ("moves", "procs")}, "approved")
    try:
        if name == "pc_app":
            return pcapps.exec_app(args)
        if name == "pc_bootstrap_winget":
            return pcapps.exec_bootstrap(args)
        if name == "pc_vendor":
            return pcapps.exec_vendor(args)
        if name == "pc_addon":
            return pcapps.exec_addon(args)
        if name == "pc_setting":
            return exec_setting(args)
        if name == "pc_close":
            return exec_close(args)
        if name == "pc_moves":
            return exec_moves(args)
        if name == "pc_undo":
            return exec_undo(args)
        if name == "pc_clean_temp":
            return exec_clean_temp(args)
        if name == "pc_move_file":
            return exec_move_file(args)
        if name == "pc_screen_setup":
            return exec_screen_setup(args)
    except PermissionError as e:
        return _bad("Refused: " + str(e))
    except Exception as e:
        return _bad(f"That didn't work: {type(e).__name__}: {config.redact(str(e))[:200]}")
    return _bad("Unknown action.")


# ------------------------------------------------------------------ screen helper
def screen_offer(cfg, lead=""):
    from . import addons
    need_v = not config.addon_enabled(cfg, "vision")
    on = bool(cfg["engines"]["screen"].get("enabled"))
    if on and not need_v:
        return None
    parts = []
    if not on:
        parts.append("switch the screen helper ON (it only looks when you ask, keeps the last 5 screenshots on this PC, analyses them with the local vision model)")
    gb = 0.0
    if need_v:
        gb = round(addons.sizes()["vision"], 1)
        parts.append(f"download the Vision add-on (about {gb} GB, resumable) that reads the screenshots")
    summary = "I will: " + "; and ".join(parts) + ".\nNote: the screen helper can SEE your screen and explain it; it cannot click or type for you."
    return _r((lead + "\n\n" if lead else "") + summary + "\n\nUse Approve or Deny below. Nothing has been changed.", "screen helper setup",
              pend("pc_screen_setup", {"enable": not on, "vision": need_v, "gb": gb}, "turn on the screen helper", summary))


def exec_screen_setup(a):
    msgs = []
    if a.get("enable"):
        cfg = config.load_config()
        cfg["engines"]["screen"]["enabled"] = True
        config.save_config(cfg)
        msgs.append("Screen helper is ON.")
    if a.get("vision"):
        from . import downloads
        downloads.install_addons(["vision"], float(a.get("gb") or 0))
        msgs.append(f"Started downloading the Vision add-on (~{a.get('gb')} GB); watch it in Downloads. When it's done, ask me about your screen.")
    return _ok(" ".join(msgs) or "Nothing to change.")


# ------------------------------------------------------------------ chat entry
VERBS = r"(?:turn|switch|enable|disable|set|change|make|use|put|go|activate|toggle|keep|stop|never|don't|dont|increase|decrease|raise|lower|reduce|mute|unmute|connect)"


def _setting_result(key, val, route):
    summary, args = setting_plan(key, val)
    if not summary:
        return None
    return _r(f"{summary}\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been changed.", route, pend("pc_setting", args, "change a Windows setting", summary))


def _mins(num, unit):
    n = int(num)
    return n * 60 if unit.startswith("h") else n


def _with_tx(res):
    """Attach the terminal commands that were run (and their output) to the answer as visible steps."""
    rows = pcapps.tx_rows()
    if res is not None and rows:
        res.setdefault("steps", []).extend({"tool": "terminal", "args": {"command": r["cmd"][:300]}, "result": f"exit {r['rc']}\n{r['out']}"[:700]} for r in rows)
    return res


def handle_chat(cfg, task, source="text"):
    """If the message is a PC-management request, answer it (read-only) or return an approval request; else None.
    Everything it runs in a terminal is shown: live in the Watch panel and as steps (command + output) in the chat."""
    pcapps.tx_begin()
    return _with_tx(_handle(cfg, task, source))


def _handle(cfg, task, source="text"):
    if not cfg.get("pcmanage", {}).get("enabled", True) or source in ("phone", "schedule"):
        return None
    t = (task or "").strip()
    if not t or len(t) > 300 or "\n" in t:
        return None
    n = pcapps.norm(t)
    if not n:
        return None
    try:
        it = pcapps.parse_app(t)
        if it:
            return _app_intent(cfg, it, t)
        return _pc_intent(cfg, n, t)
    except PermissionError as e:
        return _r("I won't do that: " + str(e), "refused", via="guard")


def _app_intent(cfg, it, t):
    k = it["kind"]
    if k == "addon":
        o = pcapps.addon_offer(cfg, it["names"], retry_task=None)
        return _r(o["text"], "add-on install", o.get("confirm"))
    if k == "app":
        o = pcapps.plan_app(it["op"], it["name"])
        return _r(o["text"], f"app {it['op']}", o.get("confirm"), via=o.get("via", "built-in"))
    if k == "winupdate":
        return _winupdate(open_page=True)
    if k == "selfupdate":
        return _r("To update AIO Hub itself, double-click **Update-AIO-Hub.bat** (it replaces only the app code and keeps your models, chats and settings), then start AIO Hub again.", "self update")
    if k == "drivers_update":
        return _drivers(update_note=True)
    return None


def _winupdate(open_page=False):
    if not pcapps.IS_WIN:
        return _r("Windows Update only exists on Windows.", "windows update")
    rc, out = ps(WINUPDATE_PS, timeout=180)
    extra = ""
    if open_page:
        open_target("ms-settings:windowsupdate")
        extra = "\n\nI opened the Windows Update page. Windows doesn't let me install updates silently from here, so click **Check for updates / Install all** there."
    return _r("Windows Update status:\n" + (out.strip() or "no information") + extra, "windows update", steps=[{"tool": "windows update", "args": {}, "result": "read-only"}])


def _drivers(update_note=False):
    if not pcapps.IS_WIN:
        return _r("Driver listing is for Windows.", "drivers")
    rc, out = ps(DRIVERS_PS, timeout=90)
    note = ""
    if update_note:
        note = ("\n\nTo update drivers safely: NVIDIA graphics driver -> run **Install-NVIDIA-Driver.bat** from the installer folder (official NVIDIA download); "
                "everything else -> Settings > Windows Update > Advanced options > Optional updates, or say \"update windows\" and I'll open it. I don't download drivers from third-party sites.")
    return _r("Drivers (display, network, audio, Bluetooth, camera):\n" + (out.strip() or "no information") + note, "drivers", steps=[{"tool": "drivers", "args": {}, "result": "read-only"}])


def _pc_intent(cfg, n, t):
    # ---- terminal visibility (a hub preference, not a system change)
    if re.search(r"\b(show|open|use|run)\b.{0,30}\b(visible|real|live)\b.{0,20}\b(terminal|powershell|window|console)\b|\blet me (watch|see) (you|it)\b.{0,25}\b(terminal|powershell|work|run|type)\b|\bshow (me )?the (terminal|powershell|console)\b", n):
        c2 = config.load_config()
        c2.setdefault("pcmanage", {})["visible_terminal"] = True
        config.save_config(c2)
        return _r("Done. From now on, every command that CHANGES something (installs, settings, closing programs) opens in a visible PowerShell window on your screen so you can watch it type and run, "
                  "after you approve it. Say \"hide the terminal\" to go back. Read-only checks always show their commands and output live in the Watch panel and in the chat.", "terminal visible")
    if re.search(r"\b(hide|close|stop showing)\b.{0,15}\b(the )?(terminal|powershell|console)\b|\brun (?:commands )?in the background\b", n):
        c2 = config.load_config()
        c2.setdefault("pcmanage", {})["visible_terminal"] = False
        config.save_config(c2)
        return _r("OK. Commands run hidden now; you still see each command and its output in the Watch panel and in the chat steps.", "terminal hidden")
    # ---- undo last cleanup
    if re.search(r"\bundo\b.{0,25}\b(clean ?up|organi[sz]e|organi[sz]ing|move|sort)", n):
        last = last_move_log()
        if not last:
            return _r("I have no cleanup to undo.", "undo")
        lp, data = last
        s = f"Put {len(data['moves'])} file(s) back into {data['root']}."
        return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been changed.", "undo cleanup", pend("pc_undo", {"log": lp}, "undo the last cleanup", s))
    # ---- screen helper (GUI-only tasks): offer to set it up when it isn't ready
    if re.search(r"\b(look at|see|read|check|watch|control|use)\b.{0,25}\b(my |the )?(screen|desktop|display)\b", n) and re.search(r"\b(turn on|enable|set ?up|install|activate|use|start)\b", n):
        o = screen_offer(cfg)
        return o or _r("The screen helper is already on and the Vision add-on is installed. Ask me e.g. \"what is on my screen?\".", "screen helper")
    # ---- Chinese / language fixes
    m = (re.match(r"^(?:change|set|switch|make|turn|put|convert)\s+(?:my\s+|the\s+)?(?:windows|pc|laptop|computer|system|display|ui|interface|language)(?:\s+(?:display|ui))?(?:\s+language)?\s+(?:to|into|in|as)?\s*(?:the\s+)?(?P<l>[a-z]+(?: [a-z]+)?)(?:\s+language)?$", n)
         or re.match(r"^(?:change|set|switch)\s+(?:my\s+)?(?:display\s+|windows\s+|system\s+)?language\s+(?:to|into)\s+(?P<l>[a-z]+(?: [a-z]+)?)$", n))
    if m and m.group("l") in LANGS:
        return _setting_result("language", LANGS[m.group("l")], "display language")
    if re.search(r"\bchinese\b", n) and re.search(r"\b(fix|change|remove|stop|switch|convert|translate|make|still)\b", n) and re.search(r"\b(windows|pc|laptop|computer|system|language|settings?)\b", n):
        return _setting_result("language", "en-US", "display language (English)")
    m = re.match(r"^(?:change|set|switch)\s+(?:my\s+)?(?:region|country|location)\s+(?:to|as)\s+(?P<c>[a-z ]+)$", n)
    if m and m.group("c").strip() in COUNTRIES:
        return _setting_result("region", COUNTRIES[m.group("c").strip()], "region")
    # ---- dark / light mode
    if re.search(r"\b(dark|light|night) (?:mode|theme)\b", n) and re.match(r"^" + VERBS + r"\b", n):
        off = bool(re.search(r"\b(off|disable|stop|remove)\b", n))
        if re.search(r"\blight (?:mode|theme)\b", n):
            val = "dark" if off else "light"
        else:
            val = "light" if off else "dark"
        return _setting_result("dark_mode", val, "dark mode")
    # ---- brightness / volume
    if re.search(r"\bbrightness\b", n) and re.match(r"^" + VERBS + r"\b", n):
        num = re.search(r"(\d{1,3})\s*(?:%|percent)?", n)
        if num and not re.search(r"\b(increase|decrease|raise|lower|reduce)\b.*\bby\b", n):
            return _setting_result("brightness", str(min(100, int(num.group(1)))), "brightness")
        d = 20 if re.search(r"\b(increase|raise|up|brighter|higher)\b", n) else -20
        if num:
            d = int(num.group(1)) * (1 if d > 0 else -1)
        return _setting_result("brightness", ("+%d" % d) if d > 0 else str(d), "brightness")
    if re.match(r"^(?:mute|unmute)\b", n) or (re.search(r"\b(volume|sound|speakers?|audio)\b", n) and re.match(r"^" + VERBS + r"\b", n)):
        if re.search(r"\bunmute\b", n) or re.search(r"\b(sound|volume|audio) on\b", n):
            return _setting_result("volume", "unmute", "volume")
        if re.search(r"\bmute\b|\b(sound|volume|audio) off\b|\bsilent\b", n):
            return _setting_result("volume", "mute", "volume")
        num = re.search(r"(\d{1,3})\s*(?:%|percent)?", n)
        if num and not re.search(r"\b(increase|decrease|raise|lower|reduce)\b", n):
            return _setting_result("volume", "set:%d" % min(100, int(num.group(1))), "volume")
        if re.search(r"\b(up|increase|raise|louder|higher)\b", n):
            return _setting_result("volume", "delta:%d" % (int(num.group(1)) if num else 20), "volume")
        if re.search(r"\b(down|decrease|lower|reduce|quieter|softer)\b", n):
            return _setting_result("volume", "delta:-%d" % (int(num.group(1)) if num else 20), "volume")
    # ---- power / sleep / screen timeout
    scope = "dc" if re.search(r"\b(on battery|battery only)\b", n) else ("ac" if re.search(r"\b(plugged in|on power|charging|on ac)\b", n) else "both")
    m = re.search(r"\b(\d{1,4})\s*(min|mins|minutes?|hours?|hrs?)\b", n)
    if re.search(r"\b(screen|display|monitor)\b.*\b(off|timeout|turn off|sleep)\b|\bturn off (?:the |my )?(?:screen|display|monitor)\b.*\b(after|in)\b", n) and re.match(r"^" + VERBS + r"\b", n):
        if m or re.search(r"\bnever\b", n):
            mins = 0 if re.search(r"\bnever\b", n) else _mins(m.group(1), m.group(2))
            return _setting_result("screen_off", "%s:%d" % (scope, mins), "screen timeout")
    if re.search(r"\b(never (?:go to )?sleep|don'?t (?:let (?:it|my \w+) )?sleep|stop (?:my )?(?:pc|laptop|computer) from sleeping|keep (?:my |the )?(?:pc|laptop|computer) awake|disable sleep)\b", n):
        return _setting_result("sleep", f"{scope}:0", "sleep")
    if re.search(r"\b(sleep|standby)\b", n) and m and re.match(r"^" + VERBS + r"\b", n):
        return _setting_result("sleep", f"{scope}:{_mins(m.group(1), m.group(2))}", "sleep")
    m = re.search(r"\bpower (?:plan|mode)\b.*\b(balanced|high performance|performance|power saver|saver|battery saver)\b", n)
    if m and re.match(r"^" + VERBS + r"\b", n):
        return _setting_result("power_plan", {"balanced": "balanced", "high performance": "performance", "performance": "performance"}.get(m.group(1), "saver"), "power plan")
    # ---- wifi connect / info
    m = re.match(r"^connect (?:to |me to )?(?:the )?wi-?fi\s+(?:network\s+|called\s+|named\s+)?(?P<w>.{1,32})$", n) or re.match(r"^connect (?:to )?(?P<w>.{1,32}?) wi-?fi$", n)
    if m:
        orig = re.search(re.escape(m.group("w")), t, re.I)
        return _setting_result("wifi_connect", orig.group(0) if orig else m.group("w"), "wifi connect")
    if re.search(r"\bwi-?fi\b.{0,20}\bpassword|\bpassword\b.{0,20}\bwi-?fi\b|\bsaved (?:wi-?fi )?passwords?\b", n):
        return _r("I don't read or reveal saved Wi-Fi passwords. If it's your own network, the password is on the router's sticker or its admin page, and Windows shows it under Network & Internet > Wi-Fi > Hardware properties.", "wifi password", via="guard")
    if re.search(r"\b(list|show|scan|available|nearby|find)\b.{0,15}\bwi-?fi(?: networks)?\b|\bwi-?fi networks\b", n) and pcapps.IS_WIN:
        rc, out = ps(WIFILIST_PS, timeout=40)
        names = sorted({l.split(":", 1)[1].strip() for l in out.splitlines() if re.match(r"\s*SSID \d+ :", l) and l.split(":", 1)[1].strip()})
        return _r("Wi-Fi networks in range:\n" + "\n".join("- " + x for x in names[:30]) if names else "No Wi-Fi networks found (is Wi-Fi turned on?).", "wifi list")
    if (re.search(r"\b(wi-?fi|wireless|internet|network|ip address|dns)\b", n) and re.search(r"\b(info|status|details|connected|signal|which|what|name|ip|address|am i)\b", n)
            and not re.search(r"\b(install|download|slow|fast)\b", n) and re.match(r"^(?:what|which|show|check|tell|am i|how strong|my|get)", n)) or re.fullmatch(r"(?:what(?:'s| is) )?my ip(?: address)?", n):
        if not pcapps.IS_WIN:
            return None
        rc, out = ps(WIFI_PS, timeout=40)
        out = "\n".join(l for l in out.splitlines() if not re.match(r"\s*(GUID|Physical address)", l, re.I))
        return _r("Network status:\n" + out.strip(), "network info", steps=[{"tool": "netsh wlan show interfaces", "args": {}, "result": "read-only"}])
    # ---- default apps (Windows blocks silent changes)
    if re.search(r"\b(default (browser|app|apps|pdf reader|media player|mail))\b", n) and re.match(r"^(?:" + VERBS + r"|open|show)\b", n):
        open_target("ms-settings:defaultapps")
        return _r("Windows doesn't allow any program (including me) to change your default apps silently, it's a protection against hijacking. I opened **Settings > Default apps** for you: pick the app, then click the file type or link type and choose it.", "default apps")
    # ---- open a Settings page / folder / program
    m = re.match(r"^(?:open|show|go to|take me to|launch)\s+(?:the\s+|my\s+)?(?P<p>[a-z\- ]+?)\s+settings$", n)
    if m and m.group("p") in PAGES:
        open_target("ms-settings:" + PAGES[m.group("p")])
        return _r(f"Opened the {m.group('p')} settings.", "open settings")
    m = re.match(r"^(?:open|show|launch|start|run)\s+(?:the\s+|my\s+)?(?P<p>[a-z0-9+#.\- ]{2,30}?)(?:\s+(?:app|program|application|folder))?$", n)
    if m:
        p = m.group("p").strip()
        kf = known_folders()
        if p in kf or p.rstrip("s") in kf or (p in ("pictures", "photos") and "pictures" in kf):
            key = p if p in kf else ("pictures" if p == "photos" else p.rstrip("s"))
            open_target(kf[key])
            return _r(f"Opened your {key} folder.", "open folder")
        if p in PROGRAMS and not re.search(r"\bfolder\b", n):
            open_target(PROGRAMS[p])
            return _r(f"Opening {p}.", "open program")
    # ---- close / frozen programs
    frozen = re.search(r"\b(frozen|not responding|hung|hanging|stuck)\b.{0,25}\b(app|apps|program|programs|window|windows|application)\b|\b(app|program|window|application)\b.{0,25}\b(frozen|not responding|hung|stuck)\b", n)
    m = re.match(r"^(?:force\s+)?(?:close|quit|kill|terminate|end task(?: for)?|force quit|force close)\s+(?:the\s+|my\s+|this\s+)?(?P<p>[a-z0-9+#.\- ]{2,30}?)(?:\s+(?:app|program|application|process|window))?$", n)
    force = bool(re.search(r"\b(force|kill|terminate|frozen|not responding|hung|stuck)\b", n))
    if frozen and re.search(r"\b(close|kill|end|fix|stop|quit|terminate|restart|unfreeze|what|which|find|check)\b", n):
        procs = find_procs(frozen=True)
        if not procs:
            return _r("Nothing is marked \"not responding\" right now. If something looks frozen, tell me its name and I'll close it.", "frozen apps")
        lst = "\n".join(f"- {p['name']} (pid {p['pid']}, {p['mb']} MB) {p['title']}" for p in procs[:10])
        s = f"Close these not-responding program(s). Unsaved work in them will be lost:\n{lst}"
        return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been closed.", "close frozen apps",
                  pend("pc_close", {"procs": [[p["pid"], p["name"]] for p in procs[:10]], "force": True}, "close frozen programs", s))
    if m:
        p = m.group("p").strip()
        pname = PROC_ALIASES.get(p, p.replace(" ", ""))
        if re.fullmatch(r"[a-z0-9+#._\-]{2,30}", pname):
            procs = find_procs(pname)
            if procs:
                lst = "\n".join(f"- {x['name']} (pid {x['pid']}, {x['mb']} MB) {x['title']}" for x in procs[:10])
                s = f"{'Force-close' if force else 'Close'} {p}:\n{lst}\n" + ("Unsaved work in it will be lost." if force else "I ask it to close politely first (it may ask you to save).")
                return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been closed.", "close program",
                          pend("pc_close", {"procs": [[x["pid"], x["name"]] for x in procs[:10]], "force": force}, "close a running program", s))
    # ---- files
    if re.search(r"\b(organi[sz]e|tidy|sort|arrange)\b.{0,20}\bdownloads?\b|\bdownloads?\b.{0,20}\b(organi[sz]e|tidy|messy)", n):
        root = known_folders()["downloads"]
        moves, counts = plan_organize(root)
        if not moves:
            return _r("Your Downloads folder has nothing to organize right now (files from the last 15 minutes and partial downloads are skipped).", "organize downloads")
        lst = "\n".join(f"- {c}: {k} file(s)" for c, k in sorted(counts.items(), key=lambda x: -x[1]))
        s = f"Move {len(moves)} file(s) in {root} into sub-folders by type:\n{lst}\nNothing is deleted, and you can say \"undo the last cleanup\"."
        return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been moved.", "organize downloads", pend("pc_moves", {"root": root, "moves": moves}, "organize Downloads", s))
    if re.search(r"\b(clean|clear|free up|tidy)\b.{0,20}\bdownloads?\b", n):
        root = known_folders()["downloads"]
        moves, size = plan_old_installers(root)
        if not moves:
            return _r("I found no installers or archives older than 30 days in Downloads.", "clean downloads")
        s = f"Move {len(moves)} installer/archive file(s) older than 30 days ({_human(size)}) from {root} into the folder _AIO-old-installers. Nothing is deleted; delete that folder yourself when happy, or say \"undo the last cleanup\"."
        return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been moved.", "clean downloads", pend("pc_moves", {"root": root, "moves": moves}, "clean old installers from Downloads", s))
    if re.search(r"\b(clean|clear|delete|empty|remove|free up)\b.{0,25}\b(temp|temporary|junk|cache)\b|\bfree up (?:disk )?space\b|\bclean (?:up )?(?:my )?(?:pc|computer|laptop)\b", n):
        d, files, size = temp_candidates()
        if not d:
            return _r("I couldn't find a safe user temp folder to clean.", "clean temp")
        if not files:
            return _r("There are no temp files older than 2 days to clean.", "clean temp")
        s = f"Delete {len(files)} temp file(s) older than 2 days ({_human(size)}) inside {d} (your user temp folder only). Files in use are skipped. Temp files are safe to delete, but this cannot be undone."
        return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been deleted.", "clean temp", pend("pc_clean_temp", {"dir": d}, "delete old temp files", s))
    if re.search(r"\b(biggest|largest|huge|big)\b.{0,15}\bfiles?\b|\bwhat(?:'s| is) (?:using|taking|eating)\b.{0,15}\b(space|storage|disk)\b", n):
        big = biggest_files()
        return _r("Largest files in your personal folders:\n" + ("\n".join(f"- {_human(s)}  {p}" for s, p in big) or "none found"), "biggest files")
    m = re.match(r"^move\s+(?:the\s+|my\s+)?(?:file\s+)?(?P<f>.{2,60}?)\s+to\s+(?:my\s+|the\s+)?(?P<d>downloads|documents|desktop|pictures|videos|music)(?:\s+folder)?$", n)
    if m:
        hits = [h for h in find_files(m.group("f"), limit=6) if not h[3]]
        if not hits:
            return _r(f"I couldn't find a file matching \"{m.group('f')}\" in your personal folders.", "move file")
        if len(hits) > 1 and not (len(hits) == 2 and hits[0][2] == hits[1][2]):
            lst = "\n".join(f"- {p}" for _, _, p, _ in hits[:5])
            return _r(f"More than one file matches \"{m.group('f')}\":\n{lst}\nSay the exact file name and I'll move it.", "move file")
        src, dstd = hits[0][2], known_folders()[m.group("d")]
        s = f"Move {src}\nto {dstd}"
        return _r(s + "\n\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been moved.", "move file", pend("pc_move_file", {"src": src, "dst_dir": dstd}, "move a file", s))
    m = (re.match(r"^(?:find|search for|search|look for|locate|where is|where are|where did i (?:save|put))\s+(?:me\s+)?(?:my\s+|the\s+|a\s+|any\s+)?(?P<q>.{2,60}?)\s*(?:(?:file|files|folder|document|pdf|photo|picture|video|doc|docx)s?)?(?:\s+(?:on|in|from)\s+(?:my\s+)?(?:pc|computer|laptop|system|downloads|documents|desktop|pictures|videos|music))?$", n))
    if m and (re.search(r"\b(files?|folders?|documents?|pdfs?|photos?|pictures?|videos?|docx?)\b|\bon my (pc|computer|laptop|system)\b|\bin (my )?(downloads|documents|desktop|pictures|videos|music)\b", n) or re.match(r"^where (is|are|did)", n)):
        q = re.sub(r"\b(file|files|folder|document|pdf|photo|picture|video|doc)s?\b", " ", m.group("q")).strip()
        if q and not re.search(r"\b(a|the|something|anything)$", q) and len(q) > 1:
            roots = None
            for k in ("downloads", "documents", "desktop", "pictures", "videos", "music"):
                if re.search(r"\b(in|from)\s+(my\s+)?" + k + r"\b", n):
                    roots = [known_folders()[k]]
            hits = find_files(q, roots)
            if not hits:
                return _r(f"I found nothing named like \"{q}\" in your personal folders (Desktop, Documents, Downloads, Pictures, Videos, Music).", "find files")
            return _r(f"Found {len(hits)} match(es) for \"{q}\" (newest first):\n" + "\n".join(f"- {p}  ({_human(s)}, {time.strftime('%Y-%m-%d', time.localtime(mt))})" for mt, s, p, _ in hits),
                      "find files", steps=[{"tool": "find_files", "args": {"q": q}, "result": f"{len(hits)} found"}])
    # ---- read-only system info
    if re.search(r"\bstartup (apps|programs|items|applications)\b|programs? that (start|run|launch|load) (with|at|on|when)\b.{0,15}(windows|startup|boot|login)|what starts (with|on|when)", n):
        rows = startup_apps()
        if rows is None:
            return _r("Startup app listing is for Windows.", "startup apps")
        return _r("Programs that start with Windows:\n" + ("\n".join("- " + r[:160] for r in rows[:30]) or "none found") +
                  "\n\nTo turn some off: Settings > Apps > Startup (say \"open startup apps settings\" and I'll open it).", "startup apps", steps=[{"tool": "startup apps", "args": {}, "result": "read-only"}])
    if re.search(r"\bwindows updates?\b|\b(is|are) (?:my )?(?:windows|pc|system|computer|laptop)\b.{0,10}\bup to date\b|\b(check|any|pending) (?:for )?(?:windows )?updates\b|\bupdates? (?:status|available)\b", n) and not re.search(r"\b(install|download)\b.*\bapp", n):
        return _winupdate(open_page=bool(re.search(r"\b(install|run|start|do|download)\b", n)))
    if re.search(r"\b(drivers?)\b", n) and re.search(r"\b(check|show|list|which|what|status|info|version|outdated|up to date|problem|missing|update|fix)\b", n) and not re.search(r"\b(install .* app)\b", n):
        return _drivers(update_note=bool(re.search(r"\b(update|fix|outdated|missing|install)\b", n)))
    if re.search(r"\b(what|which)\s+(programs|apps|applications|processes)\s+(are\s+)?(running|open)\b|\b(list|show)\s+(?:my\s+|all\s+)?(?:running\s+|open\s+)?(programs|apps|applications|processes|tasks)\b|\bwhat(?:'s| is) (?:using|eating|hogging)\b.{0,12}\b(ram|memory|cpu)\b", n):
        return _r("Programs with open windows (biggest first):\n" + list_programs(), "running programs", steps=[{"tool": "list programs", "args": {}, "result": "read-only"}])
    if re.search(r"\b(system|pc|computer|laptop)\s+(health|status|info|information|specs|specifications|performance|check|check-?up)\b|\bhow(?:'s| is) my (pc|computer|laptop|system)\b|"
                 r"\b(check|show|tell me|what(?:'s| is)|how much)\s+(?:my |the |is my |is the )?(ram|memory|cpu|gpu|processor|graphics card|disk|storage|hard drive|battery|free space|space)\b|"
                 r"\b(disk|storage|drive|hard drive) space\b|\bfree (?:disk )?space\b|\b(my|the) (pc|computer|laptop|system)\s+(?:is\s+)?(?:so\s+|very\s+)?(slow|lagging|hanging|freezing)\b|\bwhy is my (pc|computer|laptop|system) (slow|lagging|hanging|freezing)\b", n):
        parts = ("ram", "cpu", "gpu", "disk", "extra")
        if re.search(r"\b(disk|storage|drive|space)\b", n) and not re.search(r"\b(slow|health|status|specs|ram|cpu)\b", n):
            parts = ("disk",)
        txt = health_text(parts)
        tip = ""
        if re.search(r"\b(slow|lagging|hanging|freezing)\b", n):
            tip = ("\n\nThings that usually help: restart if uptime is high, close the big memory users above, say \"show startup apps\" to see what slows boot, "
                   "\"clean temp files\" to free space, and keep at least 15% of the disk free.")
        return _r("This PC right now:\n" + txt + tip, "system health", steps=[{"tool": "system health", "args": {}, "result": "read-only"}])
    return None
