"""aio-hub command line."""
import argparse, json, os, shutil, subprocess, sys
from . import __version__, ENGINES, config, detect, engines, router, store


def _print_result(r, as_json):
    if as_json:
        print(json.dumps(r, indent=1, ensure_ascii=False))
        return
    hops = " -> ".join([h["from"] for h in r.get("handoffs", [])] + [str(r.get("engine"))])
    print(f"[{hops} | {r.get('via')} {r.get('model')} | {r.get('mode', '-')} mode | {r.get('route', '')}]")
    if r.get("transcript"):
        print("heard:", r["transcript"])
    for k in ("image", "audio_file"):
        if r.get(k):
            print(f"  {k}: {r[k]}")
    for n in r.get("notes", []) or []:
        print("  note:", n)
    print(r.get("text", ""))
    for s in r.get("sources", []) or []:
        print(f"  [{s['n']}] {s['title']} - {s['url']}")


def cmd_status(a):
    from .server import status_payload
    st = status_payload()
    if a.json:
        print(json.dumps(st, indent=1))
        return 0
    print(f"AIO Hub {st['version']}  root={st['root']}  profile={st['profile']}  thinking={st['thinking']}  full-pc-access={'ON' if st['full_access'] else 'off'}")
    for e in st["engines"]:
        print(f"  {e['name']:<10} {'on ' if e['enabled'] else 'off'} mode={e['mode']:<7} local={e['local_model']:<22} api={e['api_model'] or '-':<22} runtime={e['runtime']}")
    for c in st["checks"]:
        print(f"  [{'ok' if c['ok'] else '--'}] {c['name']}: {c['detail']}")
    return 0


def cmd_detect(a):
    from . import addons
    ram, g = detect.ram_gib(), detect.gpu()
    tier, rmodel = detect.recommend(ram, g)
    picks, var = addons.recommend(ram, g)
    d = {"ram_gib": ram, "gpu": g, "tier": tier, "model": detect.TIERS[tier][0], "reasoning_model": rmodel,
         "os": sys.platform, "addons": picks, "vision_variant": var, "video": __import__("aiohub.videogen", fromlist=["x"]).recommend(ram, g),
         "addon_download_gb": round(sum(addons.sizes(var)[k] for k in picks), 1)}
    print(json.dumps(d) if a.json else "\n".join(f"{k}: {v}" for k, v in d.items()))
    return 0


def cmd_config(a):
    cfg = config.load_config()
    if a.key is None:
        print(json.dumps(cfg, indent=2))
        return 0
    node = cfg
    keys = a.key.split(".")
    if a.value is None:
        for k in keys:
            node = node[k]
        print(json.dumps(node))
        return 0
    for k in keys[:-1]:
        node = node.setdefault(k, {})
    v = a.value
    try:
        v = json.loads(v)
    except ValueError:
        pass
    node[keys[-1]] = v
    config.save_config(cfg)
    print(f"set {a.key} = {json.dumps(v)}")
    return 0


def cmd_addons(a):
    from . import addons
    cfg = config.load_config()
    if a.action == "list":
        picks, var = addons.recommend(vision=a.vision)
        sz = addons.sizes(a.vision)
        on = addons.enabled_summary(cfg)
        print(f"{'add-on':<10} {'installed':<10} {'default':<8} {'download':<9} description")
        for k, (d, _) in addons.CATALOG.items():
            print(f"{k:<10} {'yes' if on[k] else 'no':<10} {'on' if k in picks else 'off':<8} {sz[k]:>5.1f} GB  {d}")
        print(f"\ndefaults for this machine: {', '.join(picks)}  (vision: {var})")
        return 0
    if a.action == "install":
        done = addons.install(a.names or "auto", a.vision)
        print("installed/enabled:", ", ".join(done) or "none")
        return 0
    names = a.names or []
    for n in names:
        e = addons.ENGINE_FOR.get(n)
        if e:
            cfg["engines"][e]["enabled"] = a.action == "enable"
    config.save_config(cfg)
    print(a.action + "d:", ", ".join(names))
    return 0


def cmd_agents(a):
    from . import agents, engines
    if a.action == "list":
        for x in agents.overview()["agents"]:
            print(f"{x['name']:<8} {'ready' if x['ready'] else 'off  '}  {x['title']:<18} e.g. \"{x['example']}\"")
        return 0
    if len(a.rest) < 2 or a.rest[0] not in agents.AGENTS:
        print("usage: aio-hub agents run AGENT TEXT   (agents: " + ", ".join(agents.AGENTS) + ")")
        return 2
    r = engines.ask(" ".join(a.rest[1:]), engine=a.rest[0], save=False)
    print(r.get("text", ""))
    return 0


def cmd_email(a):
    import getpass
    from . import mail
    pw = getpass.getpass("App password for " + a.address + " (not your normal password; stored only in data/config/email.env): ")
    print(mail.configure(config.load_config(), a.address, a.provider, password=pw or None))
    return 0


def cmd_forex(a):
    from . import forex
    pair = forex.norm_pair(a.pair)
    if a.what == "quote":
        print(json.dumps(forex.quote(pair), indent=1))
        return 0
    cs, src = forex.candles(pair, "1d", 250)
    if a.what == "indicators":
        print(json.dumps({"pair": pair, "source": src, **forex.indicators(cs)}, indent=1, default=str))
    else:
        res = forex.backtest(pair, a.strategy, "1d", cs=cs)
        print(forex.backtest_text(res))
    return 0


def cmd_video(a):
    """Drama Video: hardware tiers table, download any tier (overrides auto-detection), make a video."""
    from . import addons, videogen
    cfg = config.load_config()
    if a.action == "tiers":
        t = videogen.table()
        if a.json:
            print(json.dumps(t, indent=1))
            return 0
        g = t["gpu"] or {}
        print(f"this PC: {t['ram_gb']} GB RAM, {g.get('name', 'no GPU')} {g.get('vram_gib', '')} -> tier {t['detected_tier']}, pick {t['pick']}")
        for tr in t["tiers"]:
            print(f"\n[{tr['tier']}] {tr['label']}{'  <- this PC' if tr['detected'] else ''}: {tr['note']}")
            for m in tr["models"]:
                h = m["here"]
                print(f"   {m['id']:<11} {m['download_gb']:>5} GB  here: {h['mode']}/{h['precision']} {h['w']}x{h['h']} {h['seconds']}s clip "
                      f"~{h['est_s_per_clip'] // 60} min, RAM peak {h['ram_peak_gb']} GB{'' if h['fits'] else ' (does NOT fit RAM)'}")
        print("\ncloud:", t["cloud"]["label"], "-", t["cloud"]["note"])
        return 0
    if a.action == "install":
        ids = []
        for x in a.what or ["auto"]:
            ids.append(videogen.recommend()[1] if x == "auto" else videogen.TIERS[x]["primary"] if x in videogen.TIERS else x)
        bad = [i for i in ids if i not in videogen.MODELS]
        if bad:
            print("unknown tier/model:", ", ".join(bad), "| tiers:", ", ".join(videogen.TIERS), "| models:", ", ".join(videogen.MODELS))
            return 2
        cfg["engines"]["video"]["download"] = ids
        config.save_config(cfg)
        addons.install(["video"])
        return 0
    text = " ".join(a.what)
    if os.path.isfile(text):
        text = open(text, encoding="utf-8").read()
    vc = cfg["engines"]["video"]
    for k in ("narrator", "letterbox"):
        if getattr(a, k, None) is not None:
            vc[k] = getattr(a, k)
    if a.grade:
        vc["grade"] = a.grade
    if a.action == "plan":
        from . import detect, movie
        mv = movie.plan(cfg, text, a.runtime or 0)
        movie.screen(mv, text)
        out = movie.to_text(mv)
        if a.out:
            open(a.out, "w", encoding="utf-8").write(out)
        print(out)
        n = sum(len(sc["shots"]) for sc in mv["scenes"])
        n = max(n, movie.shots_for_runtime(mv["runtime"])) if mv["runtime"] else n
        _, pick = videogen.recommend()
        e = movie.estimate(n, pick, detect.ram_gib(), detect.gpu())
        print(f"# {n} shots on {pick}: ~{e['per_shot_s'] // 60} min per shot, ~{e['total_s'] / 3600:.1f} h total on this PC")
        return 0
    if a.action == "make":
        if a.dry_run:
            vc["mode"] = "test"
        if a.classic:
            vc["movie"] = False
        if a.storyboard_preview:
            vc["mode"] = "storyboard"
        from . import movie
        sl = text if movie.is_shotlist(text) else None
        r = videogen.make(cfg, text, progress=lambda p: print("  ", p, flush=True), runtime=a.runtime, shotlist=sl)
        print(r["path"])
        for n in r.get("notes") or []:
            print("note:", n)
        return 0


def cmd_edit(a):
    """Editor: aio-hub edit FILE [FILE...] --do "trim the first 10 seconds and add music" | aio-hub edit check | aio-hub edit ops"""
    from . import editor
    cfg = config.load_config()
    if a.what[:1] == ["check"]:
        t = editor.tools(cfg)
        print(json.dumps({k: bool(v) for k, v in t.items()}) if a.json else "\n".join(f"{k:<12} {v or 'missing'}" for k, v in t.items()))
        return 0
    if a.what[:1] == ["ops"]:
        for k, v in editor.OPS.items():
            print(f"{k:<15} [{'/'.join(v[0])}] {v[4]}")
        return 0
    files = [os.path.abspath(f) for f in a.what]
    bad = [f for f in files if not os.path.isfile(f)]
    if bad or not a.do:
        print("usage: aio-hub edit FILE [FILE...] --do \"what to do\"  (missing: " + ", ".join(bad) + ")" if bad else "usage: aio-hub edit FILE [FILE...] --do \"what to do\"")
        return 2
    kind, main, extras = editor._split_roles(files, a.do)
    if a.plan_only:
        print(json.dumps(editor.plan(a.do, kind, len(main), extras), indent=1))
        return 0
    try:
        r = editor.run(cfg, a.do, files=files, progress=lambda p: print("  ", p, flush=True))
    except (editor.EditError, ValueError) as e:
        print("error:", e)
        return 1
    print(json.dumps(r, indent=1, default=str) if a.json else "\n".join(r["outputs"]))
    return 0


def cmd_setup_openclaw(a):
    """Point an installed OpenClaw at the hub's local model server and install the hand-off skills, so OpenClaw
    (the brain) can call the research / tools / reasoning engines."""
    exe = engines.openclaw_cmd()
    if not exe:
        print("openclaw not found on PATH")
        return 1
    cfg = config.load_config()
    model = cfg["engines"]["brain"]["local_model"]
    env = dict(os.environ, OLLAMA_API_KEY="ollama-local")
    run = lambda *args: subprocess.run([*exe, *args], env=env, capture_output=True, text=True, timeout=300)
    state = os.environ.get("OPENCLAW_STATE_DIR", os.path.join(os.path.expanduser("~"), ".openclaw"))
    base = cfg["local"]["base_url"]
    port = os.environ.get("AIO_GATEWAY_PORT", "18789")
    if not os.path.exists(os.path.join(state, "openclaw.json")):
        p = run("onboard", "--non-interactive", "--accept-risk", "--mode", "local", "--flow", "manual",
                "--auth-choice", "ollama", "--custom-base-url", base, "--custom-model-id", model,
                "--gateway-bind", "loopback", "--gateway-auth", "token", "--gateway-port", port,
                "--skip-channels", "--skip-daemon", "--skip-health", "--skip-search", "--skip-skills", "--skip-hooks",
                "--skip-ui", "--suppress-gateway-token-output", "--tailscale", "off")
        print("onboard:", "ok" if p.returncode == 0 else config.redact((p.stderr or p.stdout)[-400:]))
    for args in (("config", "set", "models.providers.ollama.baseUrl", base),
                 ("config", "set", "agents.defaults.model.primary", f"ollama/{model}"),
                 ("config", "set", "agents.defaults.thinkingDefault", "off")):
        p = run(*args)
        print(" ".join(args[2:4]), "->", "ok" if p.returncode == 0 else config.redact((p.stderr or p.stdout)[-200:]))
    # hand-off skills for the brain
    sk_root = os.path.join(state, "workspace", "skills")
    src = os.path.join(config.HUB_DIR, "openclaw-skills")
    for name in os.listdir(src):
        dst = os.path.join(sk_root, name)
        os.makedirs(dst, exist_ok=True)
        shutil.copy(os.path.join(src, name, "SKILL.md"), os.path.join(dst, "SKILL.md"))
    print("installed OpenClaw hand-off skills:", ", ".join(sorted(os.listdir(src))))
    return 0


def main(argv):
    ap = argparse.ArgumentParser(prog="aio-hub", description="AIO Hub: cooperating AI agents (core + optional add-ons), local + API.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the launcher web UI + API on 127.0.0.1")
    s.add_argument("--port", type=int)
    s.add_argument("--open", action="store_true", help="open the browser")
    s = sub.add_parser("ask", help="ask a question (auto-routed)")
    s.add_argument("task", nargs="+")
    s.add_argument("--engine", default="auto", choices=("auto",) + ENGINES)
    s.add_argument("--session")
    s.add_argument("--skill")
    s.add_argument("--stream", action="store_true")
    s.add_argument("--mode", choices=("auto", "light", "deep"))
    s.add_argument("--image", action="append", help="image file(s) for the vision agent")
    s.add_argument("--audio", help="WAV file: speech in")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("route", help="show which engine the rules would pick (no model call)")
    s.add_argument("task", nargs="+")
    s = sub.add_parser("status", help="engines + environment checks")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("detect", help="RAM/GPU and recommended model tier")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("config", help="show or set config (dotted keys), e.g. config profile hybrid")
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s = sub.add_parser("remember", help="save a fact to memory")
    s.add_argument("text", nargs="+")
    s = sub.add_parser("addons", help="list / install / enable / disable the optional agents (coding, documents, vision, voice, image, forex, browser, video, email, meeting, scan, music)")
    s.add_argument("action", choices=("list", "install", "enable", "disable"))
    s.add_argument("names", nargs="*", help="add-on names, or auto / all")
    s.add_argument("--vision", default="auto", choices=("auto", "light", "mid", "full"))
    s = sub.add_parser("video", help="Drama Video: tiers | install [8gb|16gb|24gb|32gb|48gb+|MODEL|auto] | plan STORY_OR_FILE (shot list) | make STORY_OR_SHOTLIST")
    s.add_argument("action", choices=("tiers", "install", "plan", "make"))
    s.add_argument("--runtime", type=float, default=None, help="plan/make: target length in seconds (e.g. 180 for 3 minutes)")
    s.add_argument("--out", help="plan: also write the shot list to this file (edit it, then: video make FILE)")
    s.add_argument("--classic", action="store_true", help="make: v2.6 narrated scene mode instead of movie mode")
    s.add_argument("--storyboard-preview", action="store_true", help="make: storyboard stills (labelled PREVIEW, not motion)")
    s.add_argument("--narrator", action="store_true", default=None)
    s.add_argument("--no-letterbox", dest="letterbox", action="store_false", default=None)
    s.add_argument("--grade", choices=("none", "war", "warm", "cool", "noir"))
    s.add_argument("what", nargs="*")
    s.add_argument("--json", action="store_true")
    s.add_argument("--dry-run", action="store_true", help="make: stub clips, no model (tests ffmpeg stitching, voiceover, subtitles, watermark)")
    s = sub.add_parser("edit", help='Editor: edit FILE... --do "trim the first 10 seconds and add music" | edit check | edit ops')
    s.add_argument("what", nargs="*")
    s.add_argument("--do", default="", help="what to do, in plain English")
    s.add_argument("--plan-only", action="store_true", help="print the planned operations, change nothing")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("agents", help="v2.9 agents: list | run AGENT TEXT")
    s.add_argument("action", nargs="?", default="list", choices=("list", "run"))
    s.add_argument("rest", nargs="*")
    s = sub.add_parser("email", help="Email assistant: setup ADDRESS [--provider gmail|outlook|yahoo|zoho] (asks for an app password)")
    s.add_argument("action", choices=("setup",))
    s.add_argument("address")
    s.add_argument("--provider")
    s = sub.add_parser("forex", help="quick forex helpers without the model: quote | indicators | backtest")
    s.add_argument("what", choices=("quote", "indicators", "backtest"))
    s.add_argument("pair")
    s.add_argument("--strategy", default="ema_cross", choices=("ema_cross", "rsi_reversion", "mtf_trend"))
    s = sub.add_parser("remote", help="optional remote access for the phone (Tailscale preferred, or Cloudflare Tunnel): prints/sets up the tunnel")
    s.add_argument("tool", nargs="?", default="tailscale", choices=["tailscale", "cloudflare"])
    s.add_argument("--run", action="store_true", help="run the start command (Tailscale only)")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("doctor", help="system check: paths, drive, ports, openssl fallback, runtimes (Windows-aware)")
    s.add_argument("--json", action="store_true")
    s.add_argument("--brief", action="store_true", help="only warnings and failures")
    sub.add_parser("sessions", help="list chat history")
    sub.add_parser("skills", help="list skills")
    sub.add_parser("setup-openclaw", help="wire an installed OpenClaw to the hub (model + hand-off skills)")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        from .server import serve
        serve(a.port, a.open)
        return 0
    if a.cmd == "ask":
        import base64, mimetypes
        imgs = []
        for f in a.image or []:
            with open(f, "rb") as fh:
                imgs.append("data:%s;base64,%s" % (mimetypes.guess_type(f)[0] or "image/png", base64.b64encode(fh.read()).decode()))
        audio = None
        if a.audio:
            with open(a.audio, "rb") as fh:
                audio = base64.b64encode(fh.read()).decode()
        r = engines.ask(" ".join(a.task), a.session, a.engine, a.skill, mode=a.mode, images=imgs, audio=audio,
                        source="voice" if audio else "text", on_token=(lambda t: print(t, end="", flush=True)) if a.stream else None)
        if a.stream:
            print()
        _print_result(r, a.json)
        return 0 if r.get("via") != "error" else 3
    if a.cmd == "remote":
        from . import remote
        o = remote.setup(a.tool, run=a.run)
        print(json.dumps(o, indent=1) if a.json else remote.render(o, a.tool))
        return 0 if not o["ran"] or o["ran"].get("ok") else 1
    if a.cmd == "doctor":
        from . import doctor
        chk = doctor.run()
        if a.json:
            print(json.dumps({"checks": chk, **doctor.summary(chk)}, indent=2))
        else:
            txt = doctor.render(chk, a.brief)
            if txt:
                print(txt)
            elif a.brief:
                print("System check: all good.")
        return 1 if doctor.summary(chk)["fail"] else 0
    if a.cmd == "route":
        cfg = config.load_config()
        e, why = router.route(cfg, " ".join(a.task), use_llm="never")
        from . import modes
        m, mwhy = modes.resolve(cfg, e, " ".join(a.task), None, "text")
        print(e, "-", why, f"| mode: {m} ({mwhy})")
        return 0
    if a.cmd == "remember":
        ok, msg = store.remember(" ".join(a.text))
        print(msg)
        return 0 if ok else 1
    if a.cmd == "sessions":
        for s in store.list_sessions():
            print(s["id"], f"({s['count']})", s["title"])
        return 0
    if a.cmd == "skills":
        for s in store.list_skills():
            print(f"{s['name']:<18} [{s['engine']}] {s['description']}")
        return 0
    return {"status": cmd_status, "detect": cmd_detect, "config": cmd_config,
            "setup-openclaw": cmd_setup_openclaw, "addons": cmd_addons, "forex": cmd_forex, "video": cmd_video, "edit": cmd_edit,
            "agents": cmd_agents, "email": cmd_email}[a.cmd](a)
