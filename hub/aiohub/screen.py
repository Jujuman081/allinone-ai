"""Screen helper: take a screenshot of the user's screen and let the vision engine answer a question about it
("what is this error?", "explain this form", "read what is on my screen").
Privacy rules: OFF by default (turn on in Settings); it only looks when the user asks in that request, never in the background;
the screenshot is shown in the chat, kept locally (last few only) and, by default, analysed by the LOCAL vision model only
(screen.local_only) - it is never sent to an API model unless the user turns that on; it is never used from the phone companion
or from scheduled jobs. Capture uses what the OS offers: Pillow, PowerShell/System.Drawing, screencapture, grim, gnome-screenshot, scrot, maim."""
import base64, os, shutil, subprocess, sys, tempfile, time
from . import config

OUT_KIND = "images"


class ScreenError(Exception):
    pass


def _out_dir():
    d = os.path.join(config.root(), "data", "outputs", OUT_KIND)
    os.makedirs(d, exist_ok=True)
    return d


def _ps_capture(path):
    ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
          "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
          "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
          "$g=[System.Drawing.Graphics]::FromImage($bmp);$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size);"
          "$bmp.Save('%s',[System.Drawing.Imaging.ImageFormat]::Png);$g.Dispose();$bmp.Dispose()" % path.replace("'", "''"))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, capture_output=True, timeout=30)


def backends():
    """Names of the capture methods usable on this machine, in the order they are tried."""
    out = []
    try:
        import PIL.ImageGrab  # noqa
        if sys.platform in ("win32", "darwin") or os.environ.get("DISPLAY"):
            out.append("pillow")
    except Exception:
        pass
    if os.name == "nt":
        out.append("powershell")
    if sys.platform == "darwin" and shutil.which("screencapture"):
        out.append("screencapture")
    for t in ("grim", "gnome-screenshot", "scrot", "maim", "import"):
        if shutil.which(t) and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            out.append(t)
    return out


def capture_raw(path):
    errs = []
    for b in backends():
        try:
            if b == "pillow":
                from PIL import ImageGrab
                im = ImageGrab.grab(all_screens=True) if sys.platform in ("win32", "darwin") else ImageGrab.grab(xdisplay=os.environ.get("DISPLAY"))
                im.convert("RGB").save(path)
            elif b == "powershell":
                _ps_capture(path)
            elif b == "screencapture":
                subprocess.run(["screencapture", "-x", path], check=True, timeout=20)
            elif b == "grim":
                subprocess.run(["grim", path], check=True, timeout=20)
            elif b == "gnome-screenshot":
                subprocess.run(["gnome-screenshot", "-f", path], check=True, timeout=20)
            elif b == "scrot":
                subprocess.run(["scrot", "-o", path], check=True, timeout=20)
            elif b == "maim":
                subprocess.run(["maim", path], check=True, timeout=20)
            elif b == "import":
                subprocess.run(["import", "-window", "root", path], check=True, timeout=20)
            if os.path.exists(path) and os.path.getsize(path) > 500:
                return b
        except Exception as e:
            errs.append(f"{b}: {type(e).__name__}")
    raise ScreenError("I couldn't take a screenshot on this computer (" + ("; ".join(errs) or "no capture tool or display found") +
                      "). On Linux install scrot or gnome-screenshot; on Windows/macOS it should work out of the box.")


def capture(cfg):
    """Take a screenshot, downscale it, keep only the newest few. Returns {"file", "path", "w", "h", "backend"}."""
    sc = cfg.get("screen", {})
    name = time.strftime("screen-%Y%m%d-%H%M%S.png")
    path = os.path.join(_out_dir(), name)
    backend = capture_raw(path)
    w = h = 0
    try:
        from PIL import Image
        im = Image.open(path)
        im.load()
        mw = int(sc.get("max_width", 1280))
        if im.width > mw:
            im = im.resize((mw, int(im.height * mw / im.width)), Image.LANCZOS)
        im.convert("RGB").save(path, optimize=True)
        w, h = im.size
    except Exception:
        pass
    keep = int(sc.get("keep", 5))
    shots = sorted(f for f in os.listdir(_out_dir()) if f.startswith("screen-") and f.endswith(".png"))
    for f in shots[:-keep] if keep > 0 else shots:
        try:
            os.remove(os.path.join(_out_dir(), f))
        except OSError:
            pass
    return {"file": name, "path": path, "w": w, "h": h, "backend": backend}


def data_url(path):
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode()


def purge():
    n = 0
    for f in os.listdir(_out_dir()):
        if f.startswith("screen-"):
            try:
                os.remove(os.path.join(_out_dir(), f))
                n += 1
            except OSError:
                pass
    return n
