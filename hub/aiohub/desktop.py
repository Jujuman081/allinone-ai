"""Optional live desktop preview (only served while 'Full PC access' is ON; see server /api/watch/desktop).
One JPEG per call, using what the OS already provides: PowerShell + System.Drawing (Windows), screencapture (macOS),
scrot / gnome-screenshot / ImageMagick import / grim (Linux). Nothing is saved to disk by the hub."""
import os, shutil, subprocess, sys, tempfile


class DesktopError(Exception):
    pass


PS = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
      "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;$g=[System.Drawing.Graphics]::FromImage($bmp);"
      "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);$s=New-Object System.Drawing.Bitmap 960,([int](960*$b.Height/$b.Width));"
      "$g2=[System.Drawing.Graphics]::FromImage($s);$g2.DrawImage($bmp,0,0,960,$s.Height);$s.Save($args[0],[System.Drawing.Imaging.ImageFormat]::Jpeg)")


def grab():
    fd, tmp = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    try:
        if os.name == "nt":
            cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", "& {" + PS + "}", tmp]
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
        p = subprocess.run(cmd, capture_output=True, timeout=15)
        if p.returncode != 0 or not os.path.getsize(tmp):
            raise DesktopError("screen capture failed: " + p.stderr.decode("utf-8", "replace")[:120])
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
