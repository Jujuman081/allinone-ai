# Changelog — built by JUJUMAN

## v2.2.0
- **Scheduler** (new core agent): natural-language reminders and automations (once / every N / daily / weekly / monthly) with launcher bell + toasts, OS notification, spoken alerts (Piper) and phone delivery. Unattended jobs run restricted (no Tools, Browser, Screen, Image, Full PC access); a job cannot create jobs; missed runs are skipped and announced. List / cancel / pause / resume in chat or on the new Schedule tab.
- **Phone companion** (off by default, LAN only): separate small server, QR + one-time code pairing, hashed revocable device tokens, read-only agent set, mobile page with chat, mic, alerts and schedule, HTTPS via a self-signed cert when openssl is present, audit log without message text.
- **Translator** (new core agent): English, French, Arabic, Nigerian Pidgin, Hausa, Yoruba, Igbo (+ Spanish, Portuguese, German, Swahili). Per-language reliability notes (Hausa/Yoruba/Igbo rated **poor** on small local models), back-translation check with a "probably wrong" warning, stuck-generation handling, Translator → Voice chain that speaks the translation verbatim, French/Arabic Piper voices on demand.
- **Screen helper** (new core agent, off by default): screenshot on request only, local vision model only, last 5 kept, purge button, refuses phone/schedule sources.
- **Download manager**: one queue for models, add-ons and voices with progress, speed, ETA, free-disk check, pause / resume / cancel, resumable partial files, a Downloads tab and a progress pill in the launcher.
- 15 agents. 34 new tests (107 total).
- **Fix (affects v2.1.0):** the launcher chat box did nothing in the browser because `send()` assigned `prevEng` before declaring it (a JavaScript "cannot access before initialization" error). The CLI, API, phone page and scheduler were not affected. Fixed here, with a regression test. If you are on v2.1.0, update.

## v2.1.0
- 12 cooperating agents: core (brain, research, tools, reasoning, team) + add-ons (coding, documents, vision, voice, image, forex, browser). Add-ons load on demand; installer lists sizes.
- Auto engine picker by default; router + team planner chain agents; shared context and memory; reviewer pass.
- Light / Auto / Deep thinking modes with streaming and escalation.
- Forex agent, backtests, walk-forward, paper account, gated live trading (OANDA v20 + MT5), hard limits, kill switch, audit trail. Live trading is OFF by default.
- Opt-in Full PC access with confirmations, command log and guardrails.
- Wake word with custom name (local, opt-in), Browser agent (Playwright + portable Chromium), Watch view (live SSE, browser screencast, controls, replay).
- Long-term memory (secrets never stored), self-learning skills, model tiers 1.7B-70B with auto-detect, per-engine switching.
- Animated, reduce-motion-aware UI; JUJUMAN branding (splash, corner mark, About, footer, installer banners).

Next (planned small releases): see the backlog in the v2.2.0 release notes.
