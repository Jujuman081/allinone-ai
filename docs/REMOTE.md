# Phone control: Full control, live call and remote access

AIO Hub's phone companion has **two levels**:

| | Limited (default) | **Full control** (opt-in) |
|---|---|---|
| Pairing | QR code | QR code **+ your PIN** (6-12 digits) |
| Agents | only the read-only ones you allow | **any** agent: tools, browser, forex, team, screen… |
| Watch stream (steps, tool output, browser view) | no | yes |
| Live voice call | no | yes (beta, see below) |
| Chat history | its own small chat | **the same history as the desktop** |
| Risky actions | n/a (can't run them) | deleting / formatting / registry / shutdown **ask you Approve / Deny on the phone** |
| Live forex trades | n/a | each order waits for Approve / Deny on the phone (setting "Live trades need approval", default on) |

Nothing is on by default. Turn it on in **Settings → Phone companion**: *Turn on*, tick *Allow Full control phones*, set a PIN, then *Pair a Full-control phone…* and scan the QR code. The phone asks for the PIN once. After that it stays unlocked for 12 hours (2 hours when remote), then asks again. 5 wrong PINs lock PIN entry for 5 minutes.

Guardrails never change: the model never places orders itself (the trader does, under its hard limits), and spyware / credential theft requests are refused.

## What the phone page does

* **Chat**: same sessions as the desktop. Pick a session from the list, or start a new one. Messages you send from the desktop appear on the phone within seconds and vice versa. Choose an agent or leave it on auto-route; tick *deep* for deep mode.
* **Watch**: the live activity stream (steps, tool calls and results, files touched, browser view frames) with Pause / Resume / Stop. Each completed step also raises a notification: a system notification when the page is in the background and notifications are allowed, otherwise an in-page toast.
* **Approvals**: a risky tool call or live trade pops up as an Approve / Deny card on top of any tab (and as a notification). No answer within the timeout = denied.
* **Call** *(beta)*: tap the phone button and just talk. The phone streams the microphone to the PC, which detects speech, transcribes it with Whisper, answers in *light mode* and speaks back sentence by sentence with Piper. During long tasks it narrates ("Opening the site… Found it."). Start talking to interrupt it (barge-in). Say "stop" to cancel the running task, "hang up" to end. Needs the voice add-on installed, and an HTTPS page (the microphone needs it): see below.
* **Install as an app**: Android/Chrome: menu → *Install app* (or the *Install* button on the More tab). iPhone: Share → *Add to Home Screen*.

> Beta: **Web Push** (notifications while the app is closed) is implemented to the RFC 8291 test vector but has not been tested against a real push service. Browsers only allow it on a trusted HTTPS address, i.e. through the Tailscale set-up below. The in-page notifications always work while the page is open.

## Security model

* The phone server is a **separate port (8091)**. The main hub API (8089) is never reachable from a phone or a tunnel.
* On the LAN only private addresses (192.168/16, 10/8, 172.16/12, localhost) are served.
* **Remote is OFF by default.** Requests that arrive through a tunnel (they carry forwarded headers) are refused unless *Accept remote connections* is ticked, and then only Full-control phones that unlocked with the PIN are served. Limited phones can never be used remotely.
* Every request needs the device token (made at pairing, stored hashed). Rate limits apply per client (90 requests/min remote), wrong codes and wrong PINs lock out.
* A phone can be revoked at any time in Settings.

## Remote access (away from home)

Use a private tunnel. **Tailscale is the preferred option**: only your own devices can reach it.

```
aio remote tailscale            # prints the checklist and commands
aio remote tailscale --run      # runs:  tailscale serve --bg https+insecure://localhost:8091
```
1. Install Tailscale on the PC and the phone, sign in to the same account (`tailscale up`).
2. In Settings tick *Accept remote connections* (and optionally list your Tailscale login to double check callers).
3. Run the command above. Tailscale prints an address like `https://my-pc.tailnet-name.ts.net/` with a real certificate. (`tailscale serve` is private to your tailnet. **Do not use `tailscale funnel`.**)
4. On the phone open that address, make a Full-control QR code on the PC, type its 8-character code and your PIN. (A phone paired on Wi-Fi keeps its login only for that web address, so it pairs once per address.)
5. Stop with `tailscale serve --https=443 off`.

**Cloudflare Tunnel** (if you can't use Tailscale):
```
aio remote cloudflare           # prints:  cloudflared tunnel --url https://localhost:8091 --no-tls-verify
```
Run that command in its own terminal; it prints a `https://….trycloudflare.com` address that is **public on the internet**. The pairing token + PIN + rate limiting still apply, but you should put a **Cloudflare Access** policy in front (Zero Trust → Access → Applications → self-hosted, allow only your email) and keep *Accept remote connections* off when you are not using it.

`aio` means `bin/aio-hub` (`bin\aio-hub.cmd` on Windows).

## Troubleshooting

* *Call button says the microphone needs HTTPS*: open the page through the HTTPS LAN address (accept the self-signed certificate warning once) or through the tunnel address.
* *"locked: enter your PIN"*: the unlock window ended; enter the PIN again.
* *No speech*: install the Voice add-on (Settings → Add-ons) – Whisper for hearing, Piper for speaking.
