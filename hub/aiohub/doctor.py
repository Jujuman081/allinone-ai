"""System check ("doctor"): looks for the things that break a USB/Windows install and says how to fix each one.

Every OS-specific fact comes through a small `Env` object, so the Windows logic can be tested on any machine with a fake Env."""
import ctypes, os, shutil, socket, sys

from . import config

MAX_SAFE_ROOT = 100            # node_modules / model blob paths add ~150 chars; Windows' default limit is 260


class Env:
    """Real-machine facts. Tests subclass or replace the attributes."""
    os_name = os.name
    platform = sys.platform
    py_version = sys.version_info
    py_bits = 64 if sys.maxsize > 2 ** 32 else 32
    executable = sys.executable
    environ = os.environ

    def which(self, name):
        return shutil.which(name)

    def exists(self, p):
        return os.path.exists(p)

    def listdir(self, p):
        return os.listdir(p)

    def writable(self, p):
        try:
            os.makedirs(p, exist_ok=True)
            t = os.path.join(p, ".aio-write-test")
            with open(t, "w") as f:
                f.write("x")
            os.remove(t)
            return True
        except OSError:
            return False

    def free_gb(self, p):
        try:
            return shutil.disk_usage(p).free / 1e9
        except OSError:
            return None

    def port_free(self, port, host="127.0.0.1"):
        s = socket.socket()
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False
        finally:
            s.close()

    def fs_type(self, p):
        """File-system name of the drive holding `p` on Windows (NTFS / exFAT / FAT32), None elsewhere."""
        if os.name != "nt":
            return None
        try:
            drive = os.path.splitdrive(os.path.abspath(p))[0] + "\\"
            buf = ctypes.create_unicode_buffer(32)
            ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(drive), None, 0, None, None, None, buf, 32)
            return buf.value if ok else None
        except Exception:
            return None

    def long_paths_enabled(self):
        if os.name != "nt":
            return None
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
                return bool(winreg.QueryValueEx(k, "LongPathsEnabled")[0])
        except Exception:
            return None


GIT_OPENSSL = (r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files (x86)\Git\usr\bin\openssl.exe")


def _c(id_, level, msg, fix=""):
    return {"id": id_, "level": level, "msg": msg, "fix": fix}          # level: ok | info | warn | fail


def run(cfg=None, env=None, root=None):
    cfg = cfg or config.load_config()
    env = env or Env()
    root = root or config.root()
    nt = env.os_name == "nt"
    exe = ".exe" if nt else ""
    out = []
    v = env.py_version
    if (v[0], v[1]) < (3, 9):
        out.append(_c("python", "fail", f"Python {v[0]}.{v[1]} is too old", "The installer ships Python 3.12; re-run the installer."))
    else:
        out.append(_c("python", "ok", f"Python {v[0]}.{v[1]} ({env.py_bits}-bit)"))
    if env.py_bits != 64:
        out.append(_c("python64", "warn", "32-bit Python: the 8B model and faster-whisper need 64-bit.", "Use the installer's bundled 64-bit Python."))
    # ---- install folder
    if not env.writable(root):
        out.append(_c("root-write", "fail", f"Cannot write to {root}", "Pick a folder you own (or run from a USB drive that is not read-only)."))
    else:
        out.append(_c("root-write", "ok", f"Install folder is writable: {root}"))
    if len(root) > MAX_SAFE_ROOT:
        lp = env.long_paths_enabled() if nt else None
        if nt and not lp:
            out.append(_c("root-length", "warn", f"The install path is {len(root)} characters long; Windows stops at 260 and some add-ons use ~150 of that.",
                          "Install closer to the drive root (for example E:\\AllInOneAI) or enable Windows long paths."))
        else:
            out.append(_c("root-length", "info", f"Long install path ({len(root)} characters)."))
    else:
        out.append(_c("root-length", "ok", f"Install path length OK ({len(root)})"))
    if nt and any(ch in root for ch in "&^%!"):
        out.append(_c("root-chars", "warn", "The folder name contains & ^ % or !, which break .bat launchers.", "Move the folder to a path without those characters."))
    fs = env.fs_type(root)
    if fs:
        if fs.upper() == "FAT32":
            out.append(_c("fs", "fail", "The drive is FAT32: files over 4 GB (every 8B model) cannot be stored.", "Reformat the drive as exFAT or NTFS (right-click the drive > Format)."))
        else:
            out.append(_c("fs", "ok", f"Drive file system: {fs}"))
    free = env.free_gb(root)
    if free is not None:
        out.append(_c("disk", "warn" if free < 8 else "ok", f"{free:.1f} GB free on the install drive" + (" (the 8B model alone needs ~5.2 GB)" if free < 8 else ""),
                      "Free some space or use a bigger drive." if free < 8 else ""))
    # ---- runtimes
    oll = os.path.join(root, "runtime", "ollama", "ollama" + exe)
    if env.exists(oll) or env.which("ollama"):
        out.append(_c("ollama", "ok", "Local model runtime found"))
    else:
        out.append(_c("ollama", "info", "No local model runtime: API mode only.", "Re-run the installer without -NoModels for local models."))
    if nt:
        pyd = os.path.dirname(env.executable)
        pth = [f for f in env.listdir(pyd) if f.endswith("._pth")] if env.exists(pyd) else []
        if pth:
            txt = ""
            try:
                with open(os.path.join(pyd, pth[0]), encoding="utf-8", errors="ignore") as f:
                    txt = f.read()
            except OSError:
                pass
            if "#import site" in txt.replace(" ", ""):
                out.append(_c("embed-site", "info", "Embedded Python: 'import site' is off until you install an add-on that needs pip (it is switched on automatically)."))
            else:
                out.append(_c("embed-site", "ok", "Embedded Python can load add-on libraries"))
        ps = env.which("powershell") or env.exists(os.path.join(env.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe"))
        out.append(_c("powershell", "ok" if ps else "warn", "Windows PowerShell found (screenshots, notifications, spoken alerts)" if ps else
                      "Windows PowerShell not found: screenshots, desktop notifications and speaker playback will not work.", "" if ps else "Repair Windows or restore powershell.exe."))
    # ---- ports
    for name, port in (("launcher", int(env.environ.get("AIO_HUB_PORT", 8090))), ("model server", int(env.environ.get("AIO_OLLAMA_PORT", 11435)))):
        if env.port_free(port):
            out.append(_c(f"port-{port}", "ok", f"Port {port} ({name}) is free"))
        else:
            out.append(_c(f"port-{port}", "info", f"Port {port} ({name}) is in use (fine if AIO Hub is already running).", f"Set AIO_{'HUB' if port != 11435 else 'OLLAMA'}_PORT to another number if something else owns it."))
    # ---- HTTPS for the phone page
    ossl = env.which("openssl") or next((p for p in GIT_OPENSSL if env.exists(p)), None)
    out.append(_c("openssl", "ok" if ossl else "info", "openssl found: the phone page certificate uses it" if ossl else
                  "No openssl: AIO Hub makes the phone page's certificate itself (built-in generator). Nothing to install."))
    if cfg.get("phone", {}).get("enabled"):
        out.append(_c("firewall", "info", "Phone companion is on: Windows may ask to allow Python through the firewall. Allow it for PRIVATE networks only.") if nt else
                   _c("firewall", "info", "Phone companion is on: make sure your firewall allows the phone port on your home network only."))
    # ---- optional tools
    for tool, what in (("ffmpeg", "voice notes from phones (m4a/webm)"),):
        found = env.which(tool) or env.exists(os.path.join(root, "runtime", tool, tool + exe))
        out.append(_c(tool, "ok" if found else "info", f"{tool} found" if found else f"{tool} not found: {what} falls back to the built-in decoder where possible."))
    piper = os.path.join(root, "runtime", "piper", "piper" + exe)
    out.append(_c("piper", "ok" if env.exists(piper) else "info", "Piper voice found" if env.exists(piper) else "Voice add-on not installed (spoken replies/alerts off)."))
    return out


def summary(checks):
    n = {k: sum(1 for c in checks if c["level"] == k) for k in ("ok", "info", "warn", "fail")}
    return {"fail": n["fail"], "warn": n["warn"], "ok": n["ok"], "info": n["info"], "healthy": n["fail"] == 0}


def render(checks, brief=False):
    icon = {"ok": "OK  ", "info": "info", "warn": "WARN", "fail": "FAIL"}
    lines = []
    for c in checks:
        if brief and c["level"] in ("ok", "info"):
            continue
        lines.append(f"[{icon[c['level']]}] {c['msg']}" + (f"\n        fix: {c['fix']}" if c["fix"] and c["level"] in ("warn", "fail") else ""))
    return "\n".join(lines)
