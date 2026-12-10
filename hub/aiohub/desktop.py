"""Optional live desktop preview (only served while 'Full PC access' is ON; see server /api/watch/desktop).
One JPEG per call, using what the OS already provides: PowerShell + System.Drawing (Windows), screencapture (macOS),
scrot / gnome-screenshot / ImageMagick import / grim (Linux). Nothing is saved to disk by the hub."""
import os, shutil, subprocess, sys, tempfile


class DesktopError(Exception):
    pass


def grab():
    fd, tmp = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    try:
        if os.name == "nt":
            from . import winps
            cmd, env_ = winps.build(winps.CAPTURE, path=tmp, format="jpg")
        elif sys.platform == "darwin":
            cmd = ["screencapture", "-x", "-t", "jpg", tmp]
        elif os.environ.get("WAYLAND_DISPLAY") and shutil.which("grim"):
            cmd = ["grim", "-t", "jpeg", "-q", "50", tmp]
        elif shutil.which("scrot"):
            cmd = ["scrot", "-o", "-q", "50", tmp]
        elif shutil.which("gnome-screenshot"):
            cmd = ["gnome-screenshot", "-f", tmp]
        elif shutil.which("import"):
            cmd = ["import", "-window", "root", "-resize", "960x", tmp]
        else:
            raise DesktopError("no screenshot tool found (Linux: install scrot or grim)")
        if os.name != "nt" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or sys.platform == "darwin"):
            raise DesktopError("this machine has no desktop session to capture")
        p = subprocess.run(cmd, capture_output=True, timeout=15, **({"env": env_} if os.name == "nt" else {}))
        if p.returncode != 0 or not os.path.getsize(tmp):
            raise DesktopError("screen capture failed: " + p.stderr.decode("utf-8", "replace")[:120])
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
