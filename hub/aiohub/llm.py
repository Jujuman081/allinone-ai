"""Model access: local (Ollama native API, or any OpenAI-compatible local server such as llama.cpp's llama-server)
and hosted OpenAI-compatible APIs. `complete()` applies the per-engine mode: local | api | hybrid."""
import json, re, time, urllib.request, urllib.error
from . import config

THINK_RE = re.compile(r"<think>(.*?)</think>", re.S)


class LLMError(Exception):
    pass


def _post(url, payload, headers=None, timeout=600):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise LLMError(f"HTTP {e.code}: {config.redact(body)}") from None
    except Exception as e:  # connection refused, timeout, bad JSON
        raise LLMError(f"{type(e).__name__}: {config.redact(str(e))[:200]}") from None


def _get(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def split_thinking(text):
    """Separate <think>...</think> blocks (DeepSeek-R1 / Qwen3 style) from the answer."""
    thoughts = "\n".join(t.strip() for t in THINK_RE.findall(text or ""))
    answer = THINK_RE.sub("", text or "")
    if "<think>" in answer:          # unterminated block (ran out of tokens)
        thoughts += answer.split("<think>", 1)[1]
        answer = answer.split("<think>", 1)[0]
    return answer.strip(), thoughts.strip()


def local_models(cfg):
    loc = cfg["local"]
    try:
        if loc.get("kind", "ollama") == "ollama":
            return [m["name"] for m in _get(loc["base_url"].rstrip("/") + "/api/tags").get("models", [])]
        return [m["id"] for m in _get(loc["base_url"].rstrip("/") + "/models").get("data", [])]
    except Exception:
        return None   # server not reachable


def call_local(cfg, model, messages, think=False, max_tokens=None, timeout=600):
    loc = cfg["local"]
    base = loc["base_url"].rstrip("/")
    if loc.get("kind", "ollama") == "ollama":
        opts = {"num_ctx": int(loc.get("num_ctx", 8192))}
        if max_tokens:
            opts["num_predict"] = int(max_tokens)
        payload = {"model": model, "messages": messages, "stream": False, "options": opts,
                   "keep_alive": loc.get("keep_alive", "20m"), "think": bool(think)}
        try:
            r = _post(base + "/api/chat", payload, timeout=timeout)
        except LLMError as e:
            if "think" in str(e).lower():          # model without thinking support
                payload.pop("think")
                r = _post(base + "/api/chat", payload, timeout=timeout)
            else:
                raise
        msg = r.get("message", {})
        answer, inline = split_thinking(msg.get("content", ""))
        return {"text": answer, "thinking": (msg.get("thinking") or inline or "").strip(),
                "model": model, "via": "local"}
    payload = {"model": model, "messages": messages}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    r = _post(base + "/chat/completions", payload, timeout=timeout)
    answer, thoughts = split_thinking(r["choices"][0]["message"].get("content") or "")
    return {"text": answer, "thinking": thoughts, "model": model, "via": "local"}


def call_api(api, model, messages, max_tokens=None, timeout=180):
    if not api["key"]:
        raise LLMError("no API key configured (data/config/api.env)")
    payload = {"model": model, "messages": messages}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    r = _post(api["base_url"] + "/chat/completions", payload,
              headers={"Authorization": "Bearer " + api["key"]}, timeout=timeout)
    try:
        m = r["choices"][0]["message"]
    except (KeyError, IndexError):
        raise LLMError("unexpected API response") from None
    answer, thoughts = split_thinking(m.get("content") or "")
    thoughts = (m.get("reasoning_content") or m.get("reasoning") or thoughts or "").strip()
    return {"text": answer, "thinking": thoughts, "model": model, "via": "api"}


def engine_mode(cfg, engine):
    return cfg["engines"].get(engine, {}).get("mode") or cfg.get("profile", "hybrid")


def complete(cfg, engine, messages, max_tokens=None, escalate=False):
    """Run one chat completion for `engine`, honouring local/api/hybrid. Returns dict with text, thinking,
    model, via (local|api) and notes (fallback/escalation info)."""
    ecfg = cfg["engines"][engine]
    api = config.api_settings()
    mode = engine_mode(cfg, engine)
    api_model = ecfg.get("api_model") or (api["reasoning_model"] if engine == "reasoning" else api["model"])
    hyb = cfg.get("hybrid", {})
    size = sum(len(m.get("content", "")) for m in messages)
    want_api_first = mode == "api" or (mode == "hybrid" and api["key"] and (
        escalate or (engine in hyb.get("escalate_engines", []) and size > int(hyb.get("escalate_chars", 6000)))))
    notes = []
    t0 = time.time()
    if want_api_first:
        try:
            r = call_api(api, api_model, messages, max_tokens)
            if mode == "hybrid":
                notes.append("escalated to API")
            r.update(notes=notes, seconds=round(time.time() - t0, 1))
            return r
        except LLMError as e:
            if mode == "api":
                raise
            notes.append(f"API failed ({e}); used local")
    try:
        r = call_local(cfg, ecfg["local_model"], messages, think=ecfg.get("think", False), max_tokens=max_tokens,
                       timeout=int(hyb.get("local_timeout", 600)))
        if mode == "hybrid" and api["key"] and not r["text"].strip():
            raise LLMError("empty local answer")
    except LLMError as e:
        if mode == "hybrid" and api["key"] and not want_api_first:
            notes.append(f"local failed ({e}); fell back to API")
            try:
                r = call_api(api, api_model, messages, max_tokens)
            except LLMError as e2:
                raise LLMError(f"local model: {e}; API: {e2}") from None
        else:
            raise
    r.update(notes=notes, seconds=round(time.time() - t0, 1))
    return r
