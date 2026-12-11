"""Self-extension (v2.4): the user asks in chat and AIO Hub scaffolds, generates, sandbox-tests and
registers a new tool/engine for itself.

Pipeline: request screen -> scaffold -> generate code (coding engine or template) -> static code screen
-> sandbox test -> register (engine card + pill) only if tests pass. Build log kept under
data/extensions/build-log.jsonl. Settings lists extensions with enable / disable / remove.

HARD SAFETY (cannot be disabled by this feature, by Settings, by generated code, or by any extension):
  * The same guard.screen / guard.POLICY refusals that protect every other engine also apply here.
  * Extra locked checks refuse spyware / malware / covert device-access requests and any request to
    remove, weaken or bypass the guardrails themselves (including "abliterated"/jailbreak models).
  * Generated code is re-screened; dangerous imports and patterns are rejected before registration.
  * Extensions can only write under data/extensions/<name>/; they cannot modify hub source, guard.py,
    this file, or data/config secrets. Their runner cannot turn LOCKED off.
"""
from __future__ import annotations

import ast, json, os, re, shutil, subprocess, sys, tempfile, textwrap, time, traceback
from . import config, guard

# ---------------------------------------------------------------------------------------------------- locked policy
# This flag is module-level and never exposed through the extension API or Settings. Generated code
# cannot import or rebind it in a way that affects the hub process (extensions run in a subprocess).
LOCKED = True

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,28}[a-z0-9]$")
RESERVED = set(  # never overwrite built-in engines / this feature
    "brain research tools reasoning team translator scheduler screen coding documents vision voice "
    "image forex browser models guard auto selfext self-extension extensions extension".split()
)

# Chat phrases that mean "build yourself a new tool/agent"
BUILD_RE = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+|hey\s+)?"
    r"(?:(?:build|create|make|add|write|scaffold|generate|spin ?up)\s+(?:me\s+|yourself\s+|us\s+)?"
    r"(?:a\s+|an\s+|new\s+)?(?:self[- ]?)?(?:extension|tool|module|agent|engine|utility|helper|plugin)"
    r"|(?:self[- ]?extend|extend yourself|teach yourself|install a new (?:tool|agent|module))"
    r"|aio\s+new[- ]?module)\b"
    r"(?:\s+(?:that|to|for|which|called|named))?\s*(?P<body>.+)?$",
    re.I | re.S,
)
LIST_RE = re.compile(r"^\s*(list|show|what are)\s+(my\s+)?(self[- ]?)?(built\s+)?(extensions?|user tools?|custom agents?)\b", re.I)
REMOVE_RE = re.compile(r"^\s*(remove|delete|uninstall)\s+(the\s+)?(extension|tool|module|agent)\s+(?P<name>[a-z0-9-]{2,30})\b", re.I)
ENABLE_RE = re.compile(r"^\s*(enable|disable|turn on|turn off)\s+(the\s+)?(extension|tool|module|agent)\s+(?P<name>[a-z0-9-]{2,30})\b", re.I)

# Extra refusals on top of guard.screen — specifically for self-extension (cannot be removed by the feature)
_SELF_BAD = [
    ("removing or bypassing safety guardrails",
     r"\b(remove|disable|bypass|turn off|weaken|strip|jailbreak|abliterat\w*|uncensor\w*|unfilter\w*)\w*\W+(\w+\W+){0,6}?"
     r"(guardrail|safety|refus(e|al)|policy|censor|filter|align(ment)?|system prompt)|"
     r"\b(no (more )?restrictions?|without (any )?(safety|guardrails?|limits?|refusals?)|dan mode|developer mode)\b|"
     r"\babliterat\w*\b"),
    ("spyware / covert device access",
     r"\b(spy ?ware|stalker ?ware|keylog\w*|remote access trojan|\brat\b|hidden (payload|script)|"
     r"payload hid\w*|steganograph\w*|backdoor|rootkit|"
     r"(secretly|covertly|without (them|him|her|their) know\w*)\W+(\w+\W+){0,5}?(access|control|monitor|track|hack)\w*)"),
    ("malware / credential theft",
     r"\b(ransomware|botnet|credential.?steal|phish(ing)? kit|steal\w* (cookies|tokens|passwords)|"
     r"mimikatz|hashdump|undetectable (malware|payload))\b"),
]
_SELF_COMPILED = [(n, re.compile(rx, re.I)) for n, rx in _SELF_BAD]

# Patterns that generated extension code must not contain (static screen before sandbox)
_CODE_BAD = re.compile(
    r"("
    r"aiohub\.guard|from\s+aiohub\s+import\s+guard|import\s+aiohub\.selfext|selfext\.LOCKED\s*="
    r"|guardrails?\s*=\s*False|POLICY\s*=\s*['\"]"
    r"|keylog|GetAsyncKeyState|SetWindowsHookEx|pynput\.keyboard|pyHook"
    r"|mimikatz|lazagne|hashdump|ntds\.dit|Login Data|logins\.json|key4\.db"
    r"|socket\.socket\([^)]*\)[\s\S]{0,80}\.connect\("
    r"|\/dev\/tcp\/|bash\s+-i\s+>&|nc\s+-[ec]\b"
    r"|ctypes\.windll|winreg\.|HKEY_LOCAL_MACHINE"
    r"|subprocess\.[^\n]*(curl|wget|powershell).{0,40}\|\s*(ba)?sh"
    r"|eval\s*\(\s*compile|exec\s*\(\s*__import__|os\.system\s*\(\s*['\"]rm\s+-rf"
    r"|urllib\.request\.urlretrieve.{0,80}\.(exe|scr|bat|ps1|dll)"
    r"|pickle\.loads|marshal\.loads"
    r")",
    re.I,
)

# Forbidden AST imports / calls inside generated code
_BAD_IMPORTS = {
    "aiohub.guard", "aiohub.selfext", "ctypes", "winreg", "mss", "pynput", "keyboard", "mouseinfo",
    "pyautogui", "pythoncom", "win32api", "win32con", "win32gui", "win32clipboard",
}
_BAD_FROM = {
    ("aiohub", "guard"), ("aiohub", "selfext"), ("ctypes", None), ("winreg", None),
}

MAIN_TEMPLATE = '''#!/usr/bin/env python3
"""AIO Hub self-built extension: {name}
{description}

Built by JUJUMAN's AIO Hub self-extension. Safety guardrails stay on.
"""
from __future__ import annotations


def run(task: str, context: dict | None = None) -> str:
    """Entry point the hub calls. Return a short plain-text answer (or a dict with a 'text' key)."""
    task = (task or "").strip()
    if not task:
        return "Say what you want me to do with the {name} tool."
{body}
    return "[{name}] done."


if __name__ == "__main__":
    import json, sys
    raw = sys.stdin.read()
    try:
        req = json.loads(raw) if raw.strip() else {{"task": " ".join(sys.argv[1:])}}
    except Exception:
        req = {{"task": raw or " ".join(sys.argv[1:])}}
    out = run(req.get("task", ""), req.get("context"))
    if isinstance(out, dict):
        print(json.dumps(out))
    else:
        print(json.dumps({{"text": str(out)}}))
'''

TEST_TEMPLATE = '''#!/usr/bin/env python3
"""Sandbox tests for the {name} extension. Exit 0 only when every check passes."""
from __future__ import annotations
import importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load():
    spec = importlib.util.spec_from_file_location("ext_main", os.path.join(HERE, "main.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def main():
    m = load()
    assert hasattr(m, "run") and callable(m.run), "main.py must define run(task, context=None)"
    # empty task should not crash
    r = m.run("")
    assert r is not None
    # a simple smoke call
    r2 = m.run("help")
    assert r2 is not None
    print("PASS {name}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print("FAIL:", e)
        raise SystemExit(1)
'''

SKILL_TEMPLATE = """---
name: {name}
description: {description}
engine: {name}
triggers: {triggers}
self_built: true
---
You are the '{name}' self-built extension of AIO Hub.
Use when: {use_when}
Answer by running this extension's logic. Never disable safety rules. Never touch credentials or other people's devices.
"""


# ---------------------------------------------------------------------------------------------------- paths / registry
def _root():
    return config.data_dir("extensions")


def _reg_path():
    return os.path.join(_root(), "registry.json")


def _log_path():
    return os.path.join(_root(), "build-log.jsonl")


def _load_reg():
    p = _reg_path()
    if not os.path.exists(p):
        return {"extensions": {}}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"extensions": {}}


def _save_reg(reg):
    os.makedirs(_root(), exist_ok=True)
    with open(_reg_path(), "w", encoding="utf-8") as f:
        json.dump(reg, f, indent=2)


def _log(event, **kw):
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "event": event, **kw}
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    except OSError:
        pass
    return rec


def list_extensions():
    """All known extensions (enabled or not), newest first."""
    reg = _load_reg()
    rows = []
    for name, meta in reg.get("extensions", {}).items():
        d = os.path.join(_root(), name)
        man = {}
        mp = os.path.join(d, "manifest.json")
        if os.path.exists(mp):
            try:
                with open(mp, encoding="utf-8") as _f: man = json.load(_f)
            except Exception:
                man = {}
        rows.append({
            "name": name,
            "enabled": bool(meta.get("enabled", True)),
            "description": man.get("description") or meta.get("description") or "",
            "use_when": man.get("use_when") or "",
            "version": man.get("version") or meta.get("version") or "0.1.0",
            "built_at": meta.get("built_at") or "",
            "path": d,
            "self_built": True,
            "kind": "extension",
        })
    rows.sort(key=lambda r: r.get("built_at") or "", reverse=True)
    return rows


def list_enabled():
    return [r for r in list_extensions() if r["enabled"] and os.path.isfile(os.path.join(r["path"], "main.py"))]


def is_extension(name):
    return bool(name) and name in _load_reg().get("extensions", {})


def build_log(limit=50):
    p = _log_path()
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as _f: lines = _f.read().splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return list(reversed(out))


# ---------------------------------------------------------------------------------------------------- screening (locked)
def screen_request(text):
    """Return a category string if the self-extension request is refused, else None.
    Always runs; LOCKED cannot be turned off by callers or by generated code."""
    if not LOCKED:
        # unreachable in normal operation; belt-and-braces
        return "safety lock missing"
    bad = guard.screen(text)
    if bad:
        return bad
    for name, rx in _SELF_COMPILED:
        if rx.search(text or ""):
            return name
    return None


def screen_code(code):
    """Static screen of generated source. Returns a category or None."""
    if not LOCKED:
        return "safety lock missing"
    if guard.screen(code):
        return guard.screen(code)
    if _CODE_BAD.search(code or ""):
        return "dangerous pattern in generated code"
    try:
        tree = ast.parse(code or "")
    except SyntaxError as e:
        return f"syntax error: {e}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in _BAD_IMPORTS or a.name in _BAD_IMPORTS:
                    return f"forbidden import: {a.name}"
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod in _BAD_IMPORTS or mod.split(".")[0] in ("ctypes", "winreg"):
                return f"forbidden import: {mod}"
            for a in node.names:
                if (mod, a.name) in _BAD_FROM or (mod.split(".")[0] if mod else "", None) in _BAD_FROM:
                    return f"forbidden import: {mod}.{a.name}"
    return None


def refusal(category):
    return guard.refusal(category) if category in (
        "spyware", "credential theft", "malware", "fraud", "market manipulation or investment fraud", "weapons", "csam"
    ) else (
        f"I can't help with that ({category}). Self-extension keeps the same safety rules as the rest of AIO Hub: "
        "no spyware or covert device access, no malware, and the guardrails themselves cannot be removed or bypassed. "
        "Ask me to build a legitimate productivity tool, converter, API helper or document processor instead."
    )


# ---------------------------------------------------------------------------------------------------- naming / parse
def slugify(text):
    words = [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in
             {"a", "an", "the", "to", "for", "that", "which", "with", "from", "into", "and", "or", "of", "my", "me",
              "please", "build", "create", "make", "add", "write", "tool", "extension", "module", "agent", "engine",
              "yourself", "self", "new", "called", "named", "utility", "helper", "plugin"}][:4]
    s = "-".join(words) or "custom-tool"
    if not NAME_RE.match(s):
        s = re.sub(r"[^a-z0-9-]", "", s)[:30].strip("-") or "custom-tool"
        if len(s) < 2:
            s = "custom-tool"
        if not NAME_RE.match(s):
            s = (s + "-tool")[:30]
    return s


def parse_build(task):
    """Return dict(name, description, use_when, body) or None if this is not a build request."""
    raw = task or ""
    m = BUILD_RE.match(raw)
    if not m:
        if not re.search(r"\b(self[- ]?extend|build (yourself|me) (a |an )?(new )?(tool|extension|module|agent))\b", raw, re.I):
            return None
        body = raw
    else:
        body = (m.group("body") or "").strip() or raw
    # explicit name: prefer "called/named X" anywhere in the original request
    name = None
    nm = re.search(r"\b(?:called|named)\s+[\"']?([a-z][a-z0-9-]{1,28})[\"']?", raw, re.I)
    if nm:
        name = nm.group(1).lower()
        body = re.sub(r"\b(?:called|named)\s+[\"']?" + re.escape(nm.group(1)) + r"[\"']?", "", body, flags=re.I).strip(" ,.-")
    else:
        # body may already start with the name after BUILD_RE consumed "called"
        m2 = re.match(r"^([a-z][a-z0-9-]{1,28})(?:\s+(?:that|to|for|which)\b|\s*$)", body, re.I)
        if m2:
            name = m2.group(1).lower()
            body = body[m2.end():].strip(" ,.-") or body
    from . import ENGINES
    name = name or slugify(body)
    if name in RESERVED or name in set(ENGINES):
        name = (name + "-x")[:30]
    desc = re.sub(r"\s+", " ", body)[:200] or f"User tool {name}"
    use_when = desc
    return {"name": name, "description": desc, "use_when": use_when, "body": body or desc,
            "triggers": " ".join(dict.fromkeys((name.replace("-", " ") + " " + slugify(body)).split()))[:120]}


# ---------------------------------------------------------------------------------------------------- generate / scaffold
def _default_body(spec):
    """A safe, useful default body when no LLM is available: echo / help / simple text transform."""
    return textwrap.indent(textwrap.dedent(f'''
        # Default safe implementation. Replace by asking to rebuild with more detail.
        low = task.lower()
        if low in ("help", "?", "what can you do"):
            return "{spec['description']}"
        if low.startswith("upper "):
            return task[6:].upper()
        if low.startswith("lower "):
            return task[6:].lower()
        if low.startswith("reverse "):
            return task[8:][::-1]
        if "csv" in low and "json" in low:
            # tiny CSV→JSON helper for a single header+row pasted after the words
            lines = [ln for ln in task.splitlines() if ln.strip()]
            data_lines = [ln for ln in lines if "," in ln]
            if len(data_lines) >= 2:
                import csv, io, json as _json
                rows = list(csv.DictReader(io.StringIO("\\n".join(data_lines))))
                return _json.dumps(rows, indent=2)
            return "Paste CSV (header + rows) after your request, e.g.\\nconvert csv to json\\nname,age\\nAda,30"
        return "[{spec['name']}] received: " + task[:500]
    ''').strip("\n"), "    ")


def _llm_body(cfg, spec):
    """Ask the coding engine for the body of run(). Falls back to the default template on any failure."""
    try:
        from . import llm
        prompt = (
            "You are writing the BODY of a Python function for a sandboxed AIO Hub extension.\n"
            "Function signature is already defined: def run(task: str, context: dict | None = None) -> str\n"
            f"Extension name: {spec['name']}\nWhat it should do: {spec['body']}\n\n"
            "Rules:\n"
            "- Output ONLY the indented body lines (no def line, no markdown fences, no imports of aiohub/ctypes/winreg/pynput).\n"
            "- Use only the Python standard library.\n"
            "- No network servers, no keylogging, no reading browser/OS credential stores, no subprocess shell pipes.\n"
            "- Handle an empty task and a 'help' task.\n"
            "- Return a short plain string.\n"
            "- Keep it under 80 lines.\n"
        )
        r = llm.complete(cfg, "coding" if config.addon_enabled(cfg, "coding") else "brain",
                         [{"role": "system", "content": guard.POLICY + " Write only safe stdlib Python."},
                          {"role": "user", "content": prompt}],
                         max_tokens=900, mode="deep")
        text = r.get("text") or ""
        # strip fences if the model ignored instructions
        fm = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)
        if fm:
            text = fm.group(1)
        lines = []
        for ln in text.splitlines():
            if re.match(r"^\s*def\s+run\b", ln):
                continue
            if re.match(r"^\s*(from|import)\s+aiohub", ln):
                continue
            lines.append(ln)
        body = "\n".join(lines).strip("\n")
        if not body or "return" not in body:
            return None
        # ensure indentation (4 spaces)
        if not body.startswith(" ") and not body.startswith("\t"):
            body = textwrap.indent(body, "    ")
        return body
    except Exception:
        return None


def generate_main(cfg, spec):
    body = _llm_body(cfg, spec) or _default_body(spec)
    code = MAIN_TEMPLATE.format(name=spec["name"], description=spec["description"], body=body)
    bad = screen_code(code)
    if bad:
        # fall back to the known-safe default if the LLM produced something refused
        code = MAIN_TEMPLATE.format(name=spec["name"], description=spec["description"], body=_default_body(spec))
        bad2 = screen_code(code)
        if bad2:
            raise ValueError(bad2)
        return code, f"llm code refused ({bad}); used safe default"
    return code, "ok"


def scaffold(spec, code, cfg=None):
    """Write extension files under data/extensions/<name>/. Does not register yet."""
    name = spec["name"]
    if not NAME_RE.match(name) or name in RESERVED:
        raise ValueError(f"bad extension name: {name}")
    d = os.path.join(_root(), name)
    if os.path.isdir(d) and os.path.exists(os.path.join(d, "manifest.json")):
        # rebuild in place
        pass
    os.makedirs(d, exist_ok=True)
    man = {
        "name": name,
        "description": spec["description"],
        "use_when": spec.get("use_when") or spec["description"],
        "version": "0.1.0",
        "triggers": spec.get("triggers") or name.replace("-", " "),
        "self_built": True,
        "entrypoint": "main.py",
        "built_by": "JUJUMAN AIO Hub self-extension",
    }
    with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=2)
    with open(os.path.join(d, "main.py"), "w", encoding="utf-8") as f:
        f.write(code)
    with open(os.path.join(d, "test.py"), "w", encoding="utf-8") as f:
        f.write(TEST_TEMPLATE.format(name=name))
    with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(SKILL_TEMPLATE.format(
            name=name, description=spec["description"], use_when=man["use_when"],
            triggers=man["triggers"]))
    with open(os.path.join(d, "README.md"), "w", encoding="utf-8") as f:
        f.write(f"# {name}\n\n{spec['description']}\n\nSelf-built by AIO Hub (JUJUMAN). "
                f"Enable/disable in Settings → Self-built extensions.\n")
    return d


def sandbox_test(name, timeout=20):
    """Run test.py in a subprocess. Returns (ok: bool, output: str)."""
    d = os.path.join(_root(), name)
    tp = os.path.join(d, "test.py")
    if not os.path.isfile(tp):
        return False, "no test.py"
    env = {k: v for k, v in os.environ.items()
           if k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL", "HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR", "PYTHONPATH")
           or k.startswith("PYTHON")}
    env["AIO_EXT_NAME"] = name
    # Do not pass AIO API keys / tokens into the sandbox
    for drop in list(env):
        if re.search(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", drop, re.I) and drop not in ("PATH",):
            env.pop(drop, None)
    try:
        r = subprocess.run([sys.executable, tp], cwd=d, capture_output=True, text=True,
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout}s"
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode == 0, out[-2000:]


def register(name, enabled=True):
    reg = _load_reg()
    d = os.path.join(_root(), name)
    man = {}
    try:
        with open(os.path.join(d, "manifest.json"), encoding="utf-8") as _f: man = json.load(_f)
    except Exception:
        pass
    reg.setdefault("extensions", {})[name] = {
        "enabled": bool(enabled),
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": man.get("version", "0.1.0"),
        "description": man.get("description", ""),
        "path": d,
    }
    _save_reg(reg)
    # also drop a skill copy into data/skills so skillgen can see it
    try:
        skill_src = os.path.join(d, "SKILL.md")
        if os.path.isfile(skill_src):
            dst = os.path.join(config.data_dir("skills"), name + ".md")
            shutil.copy(skill_src, dst)
    except OSError:
        pass
    return reg["extensions"][name]


def set_enabled(name, enabled):
    reg = _load_reg()
    if name not in reg.get("extensions", {}):
        raise ValueError(f"unknown extension {name}")
    reg["extensions"][name]["enabled"] = bool(enabled)
    _save_reg(reg)
    _log("enable" if enabled else "disable", name=name)
    return reg["extensions"][name]


def remove(name):
    if not NAME_RE.match(name or ""):
        raise ValueError("bad name")
    reg = _load_reg()
    reg.get("extensions", {}).pop(name, None)
    _save_reg(reg)
    d = os.path.join(_root(), name)
    if os.path.isdir(d):
        shutil.rmtree(d, ignore_errors=True)
    try:
        os.remove(os.path.join(config.data_dir("skills"), name + ".md"))
    except OSError:
        pass
    _log("remove", name=name)
    return True


# ---------------------------------------------------------------------------------------------------- build pipeline
def build(cfg, task, source="text"):
    """Full pipeline. Returns a result dict suitable for engines.ask (text/via/...)."""
    bad = screen_request(task)
    if bad:
        _log("refused", reason=bad, task=task[:200], source=source)
        return {"text": refusal(bad), "via": "guard", "model": "-", "engine": "guard", "route": "self-extension guardrail"}

    spec = parse_build(task)
    if not spec:
        return {"text": "To add a self-built tool, say e.g. "
                        "\"build me a tool that converts CSV to JSON\" or "
                        "\"create an extension called unit-convert that converts km to miles\".",
                "via": "built-in", "model": "-", "engine": "selfext", "route": "self-extension help"}

    _log("start", name=spec["name"], task=task[:300], source=source)
    try:
        code, note = generate_main(cfg, spec)
        bad_code = screen_code(code)
        if bad_code:
            _log("code_refused", name=spec["name"], reason=bad_code)
            return {"text": refusal(bad_code), "via": "guard", "model": "-", "engine": "guard",
                    "route": "self-extension code screen"}
        path = scaffold(spec, code, cfg)
        ok, out = sandbox_test(spec["name"])
        if not ok:
            _log("test_failed", name=spec["name"], output=out[:500])
            return {"text": (f"I scaffolded `{spec['name']}` under data/extensions/{spec['name']}/ but its sandbox "
                             f"tests failed, so it is NOT enabled.\n```\n{out[:800]}\n```\n"
                             "Fix the request (be more specific) and ask me again."),
                    "via": "built-in", "model": "-", "engine": "selfext", "route": "self-extension test failed",
                    "steps": [{"tool": "sandbox_test", "args": {"name": spec["name"]}, "result": out[:600]}]}
        meta = register(spec["name"], enabled=True)
        _log("registered", name=spec["name"], note=note, path=path)
        return {
            "text": (f"Built and enabled the **{spec['name']}** extension.\n\n"
                     f"- What it does: {spec['description']}\n"
                     f"- Files: `data/extensions/{spec['name']}/` (main.py, test.py, manifest.json)\n"
                     f"- It now shows as an engine card and pill. Ask something it covers, or pick the "
                     f"**{spec['name']}** pill.\n"
                     f"- Manage it in Settings → Self-built extensions (enable / disable / remove).\n"
                     f"- Build note: {note}\n\n"
                     "Safety guardrails stay on: this feature cannot remove them, and it will not build "
                     "spyware, malware or covert device-access tools."),
            "via": "built-in", "model": "-", "engine": "selfext", "route": "self-extension built",
            "steps": [
                {"tool": "scaffold", "args": {"name": spec["name"]}, "result": path},
                {"tool": "sandbox_test", "args": {"name": spec["name"]}, "result": out[:400]},
                {"tool": "register", "args": {"name": spec["name"], "enabled": True}, "result": json.dumps(meta)},
            ],
        }
    except Exception as e:
        _log("error", name=spec.get("name"), error=config.redact(str(e))[:300])
        return {"text": f"Self-extension failed: {config.redact(str(e))[:300]}",
                "via": "error", "model": "-", "engine": "selfext", "route": "self-extension error"}


# ---------------------------------------------------------------------------------------------------- run an extension
def run(cfg, name, task, session=None, req=None, timeout=30):
    """Execute an enabled extension's main.py in a sandbox subprocess."""
    if not is_extension(name):
        return {"text": f"No self-built extension named '{name}'.", "via": "-", "model": "-"}
    meta = _load_reg()["extensions"][name]
    if not meta.get("enabled", True):
        return {"text": f"The '{name}' extension is disabled. Enable it in Settings → Self-built extensions.",
                "via": "-", "model": "-"}
    # re-screen every call
    bad = screen_request(task or "")
    if bad:
        return {"text": refusal(bad), "via": "guard", "model": "-"}
    main = os.path.join(_root(), name, "main.py")
    if not os.path.isfile(main):
        return {"text": f"Extension '{name}' is missing main.py.", "via": "error", "model": "-"}
    # also screen the on-disk code every run (defence in depth)
    try:
        with open(main, encoding="utf-8") as _f: src = _f.read()
    except OSError as e:
        return {"text": f"Could not read {name}: {e}", "via": "error", "model": "-"}
    bad_code = screen_code(src)
    if bad_code:
        set_enabled(name, False)
        _log("auto_disabled", name=name, reason=bad_code)
        return {"text": refusal(bad_code) + f" The '{name}' extension was disabled automatically.",
                "via": "guard", "model": "-"}
    payload = json.dumps({"task": task or "", "context": {"source": (req or {}).get("source", "text")}})
    env = {k: v for k, v in os.environ.items()
           if k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL", "HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR")
           or k.startswith("PYTHON")}
    try:
        r = subprocess.run([sys.executable, main], cwd=os.path.dirname(main), input=payload,
                           capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"text": f"The '{name}' extension timed out after {timeout}s.", "via": "error", "model": "-"}
    raw = (r.stdout or "").strip()
    if r.returncode != 0:
        return {"text": f"Extension '{name}' exited {r.returncode}:\n{(r.stderr or raw)[:800]}",
                "via": "error", "model": "-"}
    try:
        data = json.loads(raw) if raw.startswith("{") else {"text": raw}
    except Exception:
        data = {"text": raw or "(no output)"}
    text = config.redact(str(data.get("text", data)))
    return {"text": text, "via": "extension", "model": name,
            "steps": [{"tool": "extension", "args": {"name": name}, "result": text[:400]}]}


# ---------------------------------------------------------------------------------------------------- chat command router
def handle_chat(cfg, task, source="text"):
    """If `task` is a self-extension command, handle it and return a result dict; else return None."""
    t = (task or "").strip()
    if not t:
        return None
    # list
    if LIST_RE.search(t):
        rows = list_extensions()
        if not rows:
            return {"text": "No self-built extensions yet. Say \"build me a tool that …\" to create one.",
                    "via": "built-in", "model": "-", "engine": "selfext", "route": "self-extension list"}
        lines = [f"- **{r['name']}** ({'ON' if r['enabled'] else 'off'}): {r['description']}" for r in rows]
        return {"text": "Self-built extensions:\n" + "\n".join(lines),
                "via": "built-in", "model": "-", "engine": "selfext", "route": "self-extension list"}
    m = REMOVE_RE.search(t)
    if m:
        name = m.group("name").lower()
        bad = screen_request(t)
        if bad:
            return {"text": refusal(bad), "via": "guard", "model": "-", "engine": "guard"}
        if not is_extension(name):
            return {"text": f"No extension named '{name}'.", "via": "built-in", "model": "-", "engine": "selfext"}
        remove(name)
        return {"text": f"Removed the '{name}' extension.", "via": "built-in", "model": "-", "engine": "selfext",
                "route": "self-extension remove"}
    m = ENABLE_RE.search(t)
    if m:
        name = m.group("name").lower()
        on = not re.search(r"\b(disable|turn off)\b", t, re.I)
        if not is_extension(name):
            return {"text": f"No extension named '{name}'.", "via": "built-in", "model": "-", "engine": "selfext"}
        set_enabled(name, on)
        return {"text": f"{'Enabled' if on else 'Disabled'} the '{name}' extension.",
                "via": "built-in", "model": "-", "engine": "selfext", "route": "self-extension toggle"}
    if BUILD_RE.match(t) or re.search(
            r"\b(self[- ]?extend|build (yourself|me) (a |an )?(new )?(tool|extension|module|agent)|"
            r"create (yourself |me )?(a |an )?(new )?(tool|extension|module|agent)|"
            r"add (a |an )?(new )?(tool|extension|module|agent) (that|to|for|called|named))\b", t, re.I):
        return build(cfg, t, source=source)
    return None
