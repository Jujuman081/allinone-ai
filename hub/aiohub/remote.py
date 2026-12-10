"""Optional remote access for the phone companion: set-up helper for Tailscale (preferred) or a Cloudflare Tunnel.
Nothing here is automatic: it prints the exact commands, checks what is installed, and only runs them when you pass --run.
Only the PHONE port is ever published (default 8091): never the main hub API (8089). Phones still need their pairing token
AND the PIN; the phone server rate limits and refuses remote requests unless remote access is switched on in Settings."""
import json, shutil, subprocess

from . import config


def phone_port(cfg=None):
    return int((cfg or config.load_config()).get("phone", {}).get("port", 8091))


def commands(tool, port):
    if tool == "tailscale":
        return {"install": "https://tailscale.com/download (install, then run: tailscale up)",
                "start": ["tailscale", "serve", "--bg", f"https+insecure://localhost:{port}"],
                "stop": ["tailscale", "serve", "--https=443", "off"],
                "status": ["tailscale", "serve", "status"],
                "note": "Private to your tailnet (NOT Tailscale Funnel): only your own devices can reach it, over a real Let's Encrypt certificate, so the phone's mic, "
                        "install-as-app and Web Push all work. Optionally list your Tailscale login under allowed logins to double check who is calling."}
    if tool == "cloudflare":
        return {"install": "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/ (cloudflared)",
                "start": ["cloudflared", "tunnel", "--url", f"https://localhost:{port}", "--no-tls-verify"],
                "stop": "press Ctrl+C in the terminal running cloudflared",
                "status": "the https://<random>.trycloudflare.com address printed by cloudflared",
                "note": "A quick tunnel gives a PUBLIC address. The phone server only answers paired Full-control phones that also know the PIN, with rate limiting, but "
                        "for stronger protection put a Cloudflare Access policy in front (see docs/REMOTE.md). Tailscale is the safer choice."}
    raise ValueError("tool must be tailscale or cloudflare")


def check(tool):
    exe = {"tailscale": "tailscale", "cloudflare": "cloudflared"}[tool]
    return {"tool": tool, "installed": bool(shutil.which(exe)), "path": shutil.which(exe)}


def setup(tool, run=False, cfg=None):
    cfg = cfg or config.load_config()
    port = phone_port(cfg)
    c = commands(tool, port)
    chk = check(tool)
    out = {"check": chk, "commands": c, "port": port, "enabled_in_settings": bool(cfg.get("phone", {}).get("remote", {}).get("enabled")),
           "phone_on": bool(cfg.get("phone", {}).get("enabled")), "has_pin": bool(cfg.get("phone", {}).get("pin_hash") or _has_pin()), "ran": None}
    if run:
        if not chk["installed"]:
            out["ran"] = {"ok": False, "error": f"{tool} is not installed: {c['install']}"}
        elif tool == "cloudflare":
            out["ran"] = {"ok": False, "error": "Run the cloudflared command above in its own terminal (it stays running)."}
        else:
            r = subprocess.run(c["start"], capture_output=True, text=True, timeout=60)
            out["ran"] = {"ok": r.returncode == 0, "output": (r.stdout + r.stderr).strip()[:600]}
    return out


def _has_pin():
    try:
        from . import phone
        return phone.has_pin()
    except Exception:
        return False


def render(o, tool):
    c = o["commands"]
    L = [f"Remote access for the phone companion via {tool}", ""]
    L.append(("[x] " if o["check"]["installed"] else "[ ] ") + f"{tool} installed" + ("" if o["check"]["installed"] else f"   -> {c['install']}"))
    L.append(("[x] " if o["phone_on"] else "[ ] ") + "Phone companion turned on (Settings → Phone companion)")
    L.append(("[x] " if o["has_pin"] else "[ ] ") + "Control PIN set (Settings → Phone companion → Full control)")
    L.append(("[x] " if o["enabled_in_settings"] else "[ ] ") + "'Accept remote connections' ticked in Settings (off by default)")
    L += ["", "Start:   " + (" ".join(c["start"]) if isinstance(c["start"], list) else c["start"]),
          "Stop:    " + (" ".join(c["stop"]) if isinstance(c["stop"], list) else c["stop"]),
          "Status:  " + (" ".join(c["status"]) if isinstance(c["status"], list) else c["status"]), "", c["note"], "",
          "Then open the tunnel https address on the phone and pair it there: make a Full-control QR code on the PC, copy its 8-character code, and enter it plus your PIN (a phone paired on Wi-Fi keeps its login only for that address).",
          "Add --run to run the start command for you (Tailscale).", "Full guide: docs/REMOTE.md"]
    if o["ran"]:
        L += ["", "Ran: " + json.dumps(o["ran"])]
    return "\n".join(L)
