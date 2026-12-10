"""Safe Windows PowerShell calls. Data (notification text, file paths) goes in environment variables, never into the script text:
PowerShell treats the typographic quotes ‘ ’ ‚ ‛ like a plain ', so escaping only ' breaks (or injects into) a script on text such as "don’t forget".
The script itself is sent with -EncodedCommand, so no shell quoting is involved."""
import base64, os, subprocess

DPI = ("Add-Type -TypeDefinition 'using System.Runtime.InteropServices;public class AioDpi{[DllImport(\"user32.dll\")]"
       "public static extern bool SetProcessDPIAware();}';[void][AioDpi]::SetProcessDPIAware();")   # without it a scaled (125-200%) display is captured cropped

NOTIFY = ("Add-Type -AssemblyName System.Windows.Forms;$n=New-Object System.Windows.Forms.NotifyIcon;"
          "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
          "$n.ShowBalloonTip(8000,$env:AIO_ARG_TITLE,$env:AIO_ARG_TEXT,[System.Windows.Forms.ToolTipIcon]::None);Start-Sleep 9;$n.Dispose()")
PLAY = "(New-Object Media.SoundPlayer $env:AIO_ARG_PATH).PlaySync()"
CAPTURE = (DPI + "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
           "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
           "$g=[System.Drawing.Graphics]::FromImage($bmp);$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size);"
           "$f=$env:AIO_ARG_FORMAT;if($f -eq 'jpg'){$w=960;$s=New-Object System.Drawing.Bitmap $w,([int]($w*$b.Height/$b.Width));"
           "$g2=[System.Drawing.Graphics]::FromImage($s);$g2.DrawImage($bmp,0,0,$w,$s.Height);$s.Save($env:AIO_ARG_PATH,[System.Drawing.Imaging.ImageFormat]::Jpeg);$g2.Dispose();$s.Dispose()}"
           "else{$bmp.Save($env:AIO_ARG_PATH,[System.Drawing.Imaging.ImageFormat]::Png)};$g.Dispose();$bmp.Dispose()")


def build(script, hidden=False, **data):
    """-> (argv, env). Keyword args become $env:AIO_ARG_<NAME>."""
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    argv = ["powershell", "-NoProfile", "-NonInteractive"] + (["-WindowStyle", "Hidden"] if hidden else []) + ["-EncodedCommand", enc]
    env = dict(os.environ)
    for k, v in data.items():
        env["AIO_ARG_" + k.upper()] = str(v)
    return argv, env


def run(script, timeout=30, **data):
    argv, env = build(script, **data)
    return subprocess.run(argv, env=env, check=True, capture_output=True, timeout=timeout)


def spawn(script, **data):
    argv, env = build(script, hidden=True, **data)
    return subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
