"""aio-hub command line."""
import argparse, json, os, shutil, subprocess, sys
from . import __version__, ENGINES, config, detect, engines, router, store


def _print_result(r, as_json):
    if as_json:
        print(json.dumps(r, indent=1, ensure_ascii=False))
        return
    hops = " -> ".join([h["from"] for h in r.get("handoffs", [])] + [str(r.get("engine"))])
    print(f"[{hops} | {r.get('via')} {r.get('model')} | {r.get('route', '')}]")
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
    print(f"AIO Hub {st['version']}  root={st['root']}  profile={st['profile']}")
    for e in st["engines"]:
        print(f"  {e['name']:<10} mode={e['mode']:<7} local={e['local_model']:<22} api={e['api_model'] or '-':<22} runtime={e['runtime']}")
    for c in st["checks"]:
        print(f"  [{'ok' if c['ok'] else '--'}] {c['name']}: {c['detail']}")
    return 0


def cmd_detect(a):
    ram, g = detect.ram_gib(), detect.gpu()
    tier, rmodel = detect.recommend(ram, g)
    d = {"ram_gib": ram, "gpu": g, "tier": tier, "model": detect.TIERS[tier][0], "reasoning_model": rmodel,
         "os": sys.platform}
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
    ap = argparse.ArgumentParser(prog="aio-hub", description="AIO Hub: four cooperating AI engines, local + API.")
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
    sub.add_parser("sessions", help="list chat history")
    sub.add_parser("skills", help="list skills")
    sub.add_parser("setup-openclaw", help="wire an installed OpenClaw to the hub (model + hand-off skills)")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        from .server import serve
        serve(a.port, a.open)
        return 0
    if a.cmd == "ask":
        r = engines.ask(" ".join(a.task), a.session, a.engine, a.skill)
        _print_result(r, a.json)
        return 0 if r.get("via") != "error" else 3
    if a.cmd == "route":
        e, why = router.route(config.load_config(), " ".join(a.task), use_llm="never")
        print(e, "-", why)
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
            "setup-openclaw": cmd_setup_openclaw}[a.cmd](a)
